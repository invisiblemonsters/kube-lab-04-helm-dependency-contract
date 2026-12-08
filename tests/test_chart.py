import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
INSTANCE = "app.kubernetes.io/instance"


class ChartTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bin = os.environ.get("HELM_BIN") or shutil.which("helm")
        if not cls.bin:
            raise RuntimeError("Helm 3 is required: set HELM_BIN or add helm to PATH")
        cls.bin = str(Path(cls.bin).resolve())
        temp = tempfile.TemporaryDirectory(prefix="helm-dependency-test-")
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        cls.env = {
            k: v for k, v in os.environ.items()
            if not k.upper().startswith("HELM_")
        }
        cls.env.update(
            KUBECONFIG=str(cls.work / "no-kubeconfig"),
            HELM_CONFIG_HOME=str(cls.work / "helm-config"),
            HELM_CACHE_HOME=str(cls.work / "helm-cache"),
            HELM_DATA_HOME=str(cls.work / "helm-data"),
        )
        cls.chart = cls.work / "chart" / "client"
        shutil.copytree(ROOT / "chart" / "client", cls.chart, ignore=shutil.ignore_patterns("charts"))
        shutil.copytree(ROOT / "dependency-src", cls.work / "dependency-src")
        cls.helm("dependency", "build", cls.chart, "--skip-refresh")
        cls.helm("lint", cls.chart, "--strict")
        cls.helm("lint", cls.chart, "--strict", "-f", ROOT / "examples" / "external.yaml")
        cls.helm("package", cls.chart, "--destination", cls.work)
        cls.archive = cls.work / "cache-client-0.1.0.tgz"

    @classmethod
    def helm(cls, *args, error=None):
        command = [cls.bin, *(str(arg) for arg in args)]
        result = subprocess.run(command, cwd=cls.work, env=cls.env, timeout=25,
                                capture_output=True, text=True, encoding="utf-8")
        if error is not None:
            if result.returncode == 0 or error not in result.stderr:
                raise AssertionError(f"Expected Helm failure containing {error!r}:\n{result.stdout}{result.stderr}")
            return result.stderr
        if result.returncode != 0:
            raise AssertionError(f"Helm command failed:\n{result.stdout}{result.stderr}")
        return result.stdout

    def template(self, example=None, *extra, release="demo", chart=None, error=None):
        values = ["-f", ROOT / "examples" / example] if example else []
        return self.helm("template", release, chart or self.archive, "-n", "demo",
                         *values, *extra, error=error)

    def objects(self, example=None, *extra, release="demo"):
        docs = [d for d in yaml.safe_load_all(self.template(example, *extra, release=release)) if d]
        objects = {(d["kind"], d["metadata"]["name"]): d for d in docs}
        self.assertEqual(len(objects), len(docs), "duplicate objects in rendered output")
        return objects

    def check_client(self, objects, expected, release="demo"):
        cm = objects["ConfigMap", f"{release}-connection"]
        self.assertEqual(cm["data"], expected)
        deploy = objects["Deployment", f"{release}-client"]["spec"]
        pod = deploy["template"]
        self.assertEqual(deploy["selector"]["matchLabels"], pod["metadata"]["labels"])
        self.assertEqual(pod["metadata"]["labels"][INSTANCE], release)
        self.assertEqual(pod["spec"]["containers"][0]["envFrom"],
                         [{"configMapRef": {"name": cm["metadata"]["name"]}}])
        actual = pod["metadata"]["annotations"]["checksum/connection"]
        serialized = json.dumps(expected, sort_keys=True, separators=(",", ":"))
        self.assertEqual(actual, hashlib.sha256(serialized.encode("utf-8")).hexdigest())
        return actual

    def test_bundled_archive_connects_to_the_selected_backend(self):
        bundled = self.objects("bundled.yaml")
        self.assertEqual(set(bundled), {("Service", "demo-cache"), ("Deployment", "demo-cache"),
                                       ("Deployment", "demo-client"), ("ConfigMap", "demo-connection")})
        svc = bundled["Service", "demo-cache"]
        backend = bundled["Deployment", "demo-cache"]["spec"]["template"]
        self.assertEqual(svc["spec"]["selector"], backend["metadata"]["labels"])
        self.assertNotEqual(svc["spec"]["selector"],
                            bundled["Deployment", "demo-client"]["spec"]["template"]["metadata"]["labels"])
        port, = svc["spec"]["ports"]
        target, = backend["spec"]["containers"][0]["ports"]
        self.assertEqual((port["targetPort"], port["port"]), (target["name"], 6379))
        self.assertEqual(target["containerPort"], 6379)
        checksum = self.check_client(bundled, {"REDIS_HOST": svc["metadata"]["name"], "REDIS_PORT": "6379"})
        self.assertEqual(self.check_client(self.objects(), bundled["ConfigMap", "demo-connection"]["data"]), checksum)

    def test_external_archive_has_no_backend_and_changes_checksum(self):
        external = self.objects("external.yaml")
        self.assertEqual(set(external), {("Deployment", "demo-client"), ("ConfigMap", "demo-connection")})
        digest = self.check_client(external, {"REDIS_HOST": "cache.example.invalid", "REDIS_PORT": "6380"})
        bundled = self.check_client(self.objects(), {"REDIS_HOST": "demo-cache", "REDIS_PORT": "6379"})
        self.assertNotEqual(digest, bundled)
        # A port-only override must also change the Pod template.
        changed = self.objects("external.yaml", "--set", "external.port=6381")
        self.assertNotEqual(digest, self.check_client(changed, {"REDIS_HOST": "cache.example.invalid", "REDIS_PORT": "6381"}))

    def test_external_default_port_and_boundaries(self):
        host = "cache.example.invalid"
        base = ("--set", "cache.enabled=false", "--set-string", f"external.host={host}")
        for override, expected in [(None, "6379"), (1, "1"), (65535, "65535")]:
            with self.subTest(port=override):
                flags = (*base, "--set", f"external.port={override}") if override else base
                self.check_client(self.objects(None, *flags), {"REDIS_HOST": host, "REDIS_PORT": expected})

    def test_external_host_required(self):
        self.template("broken-external.yaml", error="external.host is required when cache.enabled=false")

    def test_bundled_mode_rejects_either_external_override(self):
        for setting in ("external.host=cache.example.invalid", "external.port=6379"):
            with self.subTest(setting=setting):
                self.template("bundled.yaml", "--set", setting,
                              error="external.host and external.port must be unset in bundled mode")

    def test_schema_rejects_bad_override_types_and_bounds(self):
        for option, setting in [
            ("--set-string", "cache.enabled=false"),
            ("--set-string", "external.host=https://cache.example.invalid"),
            ("--set-string", "external.host=" + "a" * 64),
            ("--set-string", "external.port=6380"),
            ("--set", "external.port=0"),
            ("--set", "external.port=65536"),
        ]:
            with self.subTest(setting=setting):
                banner = "specifications of the schema"
                stderr = self.template("external.yaml", option, setting, error=banner)
                details = stderr.split(banner, 1)[1]
                field = setting.split("=", 1)[0]
                # Helm 3 releases report schema fields in dotted or JSON Pointer form.
                pointer = "/" + field.replace(".", "/")
                self.assertTrue(field + ":" in details or repr(pointer) + ":" in details, details)

    def test_release_isolation_and_yaml_boolean_like_name(self):
        other = self.objects(release="true")
        self.assertNotIn(("Service", "demo-cache"), other)
        self.assertEqual(other["Service", "true-cache"]["spec"]["selector"][INSTANCE], "true")
        self.check_client(other, {"REDIS_HOST": "true-cache", "REDIS_PORT": "6379"}, release="true")
        self.template(release="invalid.name", error="use a release name that starts with a letter")

    def test_external_still_needs_dependency_in_archive(self):
        broken = self.work / "missing-dependency.tgz"
        # Helm may store a dependency as an archive or as expanded chart files.
        prefix = "cache-client/charts/"
        with tarfile.open(self.archive, "r:gz") as packaged, tarfile.open(broken, "w:gz") as stripped:
            removed = []
            for member in packaged:
                if member.name.startswith(prefix):
                    removed.append(member.name)
                else:
                    stripped.addfile(member, packaged.extractfile(member) if member.isfile() else None)
        self.assertTrue(removed, "packaged chart did not vendor its local dependency")
        self.template("external.yaml", chart=broken, error="found in Chart.yaml, but missing in charts/ directory")


if __name__ == "__main__":
    unittest.main()
