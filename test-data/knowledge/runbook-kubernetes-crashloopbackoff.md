# Runbook: Kubernetes pods in CrashLoopBackOff

## Symptoms
- Pod status CrashLoopBackOff, increasing restartCount
- "Back-off restarting failed container", container terminated with exit code 1
- Deployment rollout stalled: 0/N replicas available

## Diagnosis
1. `kubectl describe pod <pod> -n <namespace>`: check Last State, exit code and events.
   - Exit code 137 / OOMKilled: memory limit too low (see memory runbook).
   - Exit code 1 shortly after start: application startup failure, usually configuration.
2. `kubectl logs <pod> -n <namespace> --previous` to read the crash reason.
3. Missing configuration is the most common cause after a release: compare the env vars and secrets
   referenced by the Deployment with what exists: `kubectl get secret -n <namespace>`.
   Example from INC-2026-0802: inventory-service 2.13 required INVENTORY_DB_DSN, which existed only in staging.

## Mitigation
- Roll back to the previous ReplicaSet: `kubectl rollout undo deployment/<service> -n <namespace>` (requires approval).
- Or create the missing Secret / ConfigMap key and restart the rollout.

## Validation
- `kubectl rollout status deployment/<service> -n <namespace>` reports all replicas available.
- No new restarts for 10 minutes.
