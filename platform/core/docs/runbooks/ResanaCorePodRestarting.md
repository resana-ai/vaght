# ResanaCorePodRestarting

**What it means.** A Core pod restarted more than 3 times in 30 minutes.

**Check**

1. `kubectl -n resana-core describe pod <pod>` gives the last state's reason:
   - `OOMKilled`: the memory limit is too low for the load;
   - `Error` with an exit code: the application failed;
   - liveness failures: the event list shows them.
2. `kubectl -n resana-core logs <pod> --previous` shows why the process exited.

**Fix**

- `OOMKilled`: raise the role's `resources.limits.memory`. For the API, also look at large
  uploads and AI responses. Watch `container_memory_working_set_bytes`.
- Liveness failures under load: the process is too busy to answer `/livez`. Add replicas, or
  raise the role's CPU request.
- Exits at start: a setting is wrong or a dependency is unreachable. The last log lines name it.
