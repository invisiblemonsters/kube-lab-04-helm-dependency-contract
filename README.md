# Kubernetes Lab 04: Helm Dependency Contract

A production override can disable a bundled Redis subchart without updating
its client's endpoint. This chart uses `cache.enabled` for both Helm's aliased
subchart condition and the client connection config. Bundled mode derives the
host from the Redis Service name; external mode requires an explicit host and
renders neither the bundled Service nor its Deployment. Contradictory values
fail instead of rendering a client pointed at the wrong cache.

[Lab 03](https://github.com/invisiblemonsters/kube-lab-03-helm-config-rollout)
hashed packaged files to trigger a rollout on config changes. Here the Pod
template hashes the compact JSON used for its connection ConfigMap. That
matters for `envFrom`: existing Pods don't pick up those environment-variable
changes until they restart.

## Try it offline

From the repository root with Helm 3 on `PATH`:

```sh
helm dependency build chart/client --skip-refresh
helm package chart/client
helm template demo cache-client-0.1.0.tgz -n demo -f examples/bundled.yaml
helm template demo cache-client-0.1.0.tgz -n demo -f examples/external.yaml
```

Bundled mode renders `demo-cache:6379`. External mode renders
`cache.example.invalid:6380` and no Redis backend. Replace the last values file
with `examples/broken-external.yaml` to see the missing-host error. If you omit
`external.port`, it defaults to 6379; ports must be integers from 1 to 65535.
Use lowercase DNS hostnames without a trailing dot, and dash-separated release
names that start with a letter (no dots). Leave `external.host` and
`external.port` unset in bundled mode.

The dependency lives under `dependency-src/`, so the locked build needs no
remote chart repo. Helm still requires the dependency archive to be present
when rendering an external-mode release: the condition controls what gets
rendered, not what gets packaged. Pass a complete chart to consumers even if
a specific environment disables the subchart.

## Tests

With Python 3.10+ and Helm 3 on `PATH` (or `HELM_BIN` set to its path):

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

The suite runs real dependency build, lint, package, and template commands
with an isolated Helm environment. It checks the packaged chart in both
modes, Service wiring, connection checksums, invalid overrides, and a missing
dependency. No Kubernetes API is called.

## Limitations

The bundled demo is ephemeral, uses plain TCP without credentials, and is not
production-ready. The external host is a placeholder. Rendering does not
check DNS, run containers, connect to Redis, or verify rollout health. The
Helm lock records the dependency declaration, not a hash of the local
subchart's files; track and review those files in version control.

MIT licensed.
