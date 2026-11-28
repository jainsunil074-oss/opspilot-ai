"""Curated per-category troubleshooting knowledge.

Used (a) as the deterministic fallback when no LLM is configured, and (b) as a safety net when
LLM output is rejected. Everything here is phrased as a *hypothesis* to verify, never as a fact.
Commands are examples to display to an engineer; the platform never executes them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from backend.schemas.common import IssueCategory


@dataclass(frozen=True)
class PlaybookAction:
    title: str
    description: str
    risk: str  # low | medium | high
    command: str | None = None
    expected: str = "The check completes and the output confirms or rules out this cause."
    validation: str = "Error rate for the affected service drops in logs/metrics."
    rollback: str | None = None


@dataclass(frozen=True)
class Playbook:
    likely_cause: str
    hypotheses: tuple[str, ...]
    actions: tuple[PlaybookAction, ...]
    prerequisites: tuple[str, ...] = field(default_factory=tuple)


_COMMON_PREREQS = (
    "Access to the service's logs, dashboards and deployment history",
    "An incident channel / change ticket opened per your change-management process",
)

PLAYBOOKS: dict[IssueCategory, Playbook] = {
    IssueCategory.DATABASE_CONNECTION: Playbook(
        likely_cause="The service cannot obtain database connections: the pool is exhausted or the "
        "database is unreachable/overloaded.",
        hypotheses=(
            "Connection pool exhausted by slow queries or leaked connections",
            "Database host unavailable, failing over, or at its max_connections limit",
            "Network/DNS issue between the service and the database",
        ),
        actions=(
            PlaybookAction(
                "Check database health and connection count",
                "Verify the database is up and compare active connections to max_connections.",
                "low",
                'psql -h <db-host> -c "select count(*), state from pg_stat_activity group by state;"',
                "Database responds; connection counts are visible.",
            ),
            PlaybookAction(
                "Identify long-running or blocking queries",
                "Look for queries holding connections open (locks, missing indexes).",
                "low",
                'psql -h <db-host> -c "select pid, now()-query_start as age, state, left(query,80) '
                "from pg_stat_activity where state<>'idle' order by age desc limit 20;\"",
            ),
            PlaybookAction(
                "Review pool configuration and recent deploys",
                "Compare pool size/timeouts with traffic; check whether a recent release changed query "
                "patterns or pool settings.",
                "low",
            ),
            PlaybookAction(
                "Terminate runaway queries (with approval)",
                "If specific queries are blocking the pool, terminate them after confirming impact.",
                "high",
                'psql -h <db-host> -c "select pg_terminate_backend(<pid>);"',
                "Blocked sessions are released and the pool recovers.",
                rollback="Not reversible: the terminated transaction is rolled back by Postgres; "
                "re-run the business operation if required.",
            ),
        ),
    ),
    IssueCategory.HTTP_5XX: Playbook(
        likely_cause="The service is returning HTTP 5xx errors, most likely triggered by a failing "
        "downstream dependency or an unhandled code path.",
        hypotheses=(
            "A downstream dependency is failing or returning unexpected responses",
            "A recent deployment introduced a regression in the failing endpoint",
            "Resource exhaustion (threads, connections) in the service",
        ),
        actions=(
            PlaybookAction(
                "Correlate errors with deploys and dependency health",
                "Check deployment history and the status of upstream/downstream dependencies "
                "around the first error timestamp.",
                "low",
            ),
            PlaybookAction(
                "Inspect a failing request end to end",
                "Use a trace ID from the evidence to follow one failed request across services.",
                "low",
            ),
            PlaybookAction(
                "Enable/verify circuit breaker and fallback",
                "Ensure the failing dependency is isolated so errors do not cascade.",
                "medium",
            ),
            PlaybookAction(
                "Roll back the latest release if it correlates",
                "If errors started with a deploy, roll back to the previous version.",
                "high",
                "kubectl rollout undo deployment/<service> -n <namespace>",
                "Previous ReplicaSet becomes active and 5xx rate returns to baseline.",
                rollback="kubectl rollout undo deployment/<service> --to-revision=<new-revision>",
            ),
        ),
    ),
    IssueCategory.MEMORY_PRESSURE: Playbook(
        likely_cause="The process is running close to its memory limit, causing long GC pauses and "
        "risking OOM kills.",
        hypotheses=(
            "Memory leak or unbounded cache growth",
            "Workload/traffic increase beyond the configured memory limit",
            "Limit set too low for the current data volume",
        ),
        actions=(
            PlaybookAction(
                "Confirm memory trend and GC behaviour",
                "Check memory usage over time and GC pause metrics for the affected instances.",
                "low",
                "kubectl top pod -n <namespace> -l app=<service>",
            ),
            PlaybookAction(
                "Capture a heap profile",
                "Take a heap dump/profile from one instance to identify the dominant allocations.",
                "medium",
            ),
            PlaybookAction(
                "Reduce cache size or ingest rate",
                "Lower cache limits or throttle ingestion to relieve pressure.",
                "medium",
            ),
            PlaybookAction(
                "Temporarily raise the memory limit (with approval)",
                "Increase the container memory limit while the root cause is fixed.",
                "high",
                "kubectl set resources deployment/<service> -n <namespace> --limits=memory=<new>",
                "Pods restart with the new limit and memory headroom increases.",
                rollback="kubectl set resources deployment/<service> -n <namespace> --limits=memory=<old>",
            ),
        ),
    ),
    IssueCategory.AUTH_FAILURE: Playbook(
        likely_cause="Repeated authentication failures, consistent with a brute-force/credential "
        "stuffing attempt or a misconfigured client.",
        hypotheses=(
            "Automated brute-force attempt from a small set of source IPs",
            "A client or integration using expired/rotated credentials",
        ),
        actions=(
            PlaybookAction(
                "Identify source IPs and targeted accounts",
                "Aggregate failures by source IP and username to scope the activity.",
                "low",
            ),
            PlaybookAction(
                "Confirm no successful logins from the offending sources",
                "Search for successful authentications from the same IPs after the failures.",
                "low",
            ),
            PlaybookAction(
                "Block or rate-limit offending IPs (with approval)",
                "Add a temporary deny rule at the edge/firewall for confirmed malicious sources.",
                "high",
                "<cloud-cli> network deny-rule add --source <ip>/32",
                "Further attempts from the source are blocked.",
                rollback="Remove the temporary deny rule once the activity stops.",
            ),
            PlaybookAction(
                "Enforce key-based auth / MFA",
                "Disable password auth for SSH and require MFA for interactive accounts.",
                "medium",
            ),
        ),
    ),
    IssueCategory.K8S_POD_CRASH: Playbook(
        likely_cause="Pods are crashing on startup and Kubernetes is backing off restarts "
        "(CrashLoopBackOff).",
        hypotheses=(
            "Missing or invalid configuration/secret in the new release",
            "Application error during startup introduced by the latest image",
            "Container killed for exceeding its memory limit (OOMKilled)",
        ),
        actions=(
            PlaybookAction(
                "Inspect pod events and last termination reason",
                "Check why the container exited (exit code, OOMKilled, probe failures).",
                "low",
                "kubectl describe pod <pod> -n <namespace>",
            ),
            PlaybookAction(
                "Read logs from the previous container instance",
                "The crash reason is usually in the last lines before exit.",
                "low",
                "kubectl logs <pod> -n <namespace> --previous",
            ),
            PlaybookAction(
                "Verify required config and secrets exist",
                "Compare env vars/secrets referenced by the deployment with what exists in the namespace.",
                "low",
                "kubectl get deployment <service> -n <namespace> -o yaml | grep -A3 env",
            ),
            PlaybookAction(
                "Roll back to the last healthy revision (with approval)",
                "Restore service while the configuration is fixed.",
                "high",
                "kubectl rollout undo deployment/<service> -n <namespace>",
                "Pods become Ready on the previous revision.",
                rollback="kubectl rollout undo deployment/<service> --to-revision=<new-revision>",
            ),
        ),
    ),
    IssueCategory.NETWORK: Playbook(
        likely_cause="Services cannot reach a network destination (no route / resets / DNS failures).",
        hypotheses=(
            "Routing, security-group or network-policy change blocking the destination subnet",
            "Destination host or node down",
            "DNS resolution failure for external dependencies",
        ),
        actions=(
            PlaybookAction(
                "Test connectivity from an affected workload",
                "Check reachability and DNS from inside the affected pod/host.",
                "low",
                "kubectl exec -n <namespace> <pod> -- sh -c 'nc -vz <ip> <port>; nslookup <host>'",
            ),
            PlaybookAction(
                "Review recent network/infra changes",
                "Check security groups, network policies, route tables and VPN/peering changes.",
                "low",
            ),
            PlaybookAction(
                "Check health of the destination",
                "Verify the destination service/node is running and listening.",
                "low",
            ),
        ),
    ),
    IssueCategory.DISK: Playbook(
        likely_cause="A filesystem is full or read-only, causing writes to fail.",
        hypotheses=(
            "Log or temp-file growth filled the volume",
            "Volume undersized for the workload",
        ),
        actions=(
            PlaybookAction(
                "Find the full filesystem and largest directories",
                "Identify what is consuming space.",
                "low",
                "df -h && du -xh / 2>/dev/null | sort -rh | head -20",
            ),
            PlaybookAction(
                "Free space safely (with approval)",
                "Remove rotated logs or temp files after confirming they are not needed.",
                "high",
                "find /var/log -name '*.gz' -mtime +7 -delete",
                "Free space increases and writes succeed.",
                rollback="Deleted files cannot be restored; take a snapshot first if unsure.",
            ),
        ),
    ),
    IssueCategory.TIMEOUT: Playbook(
        likely_cause="Requests are exceeding their deadline, usually due to a slow dependency.",
        hypotheses=("Slow downstream dependency", "Timeouts configured too aggressively"),
        actions=(
            PlaybookAction(
                "Find the slow hop with traces",
                "Use trace IDs from the evidence to locate the slow span.",
                "low",
            ),
            PlaybookAction(
                "Compare latency with baseline",
                "Check p95/p99 latency of the dependency versus normal.",
                "low",
            ),
        ),
    ),
}

_GENERIC = Playbook(
    likely_cause="Application errors were detected; the logs alone do not identify a specific cause.",
    hypotheses=("A code path is failing for a subset of requests",),
    actions=(
        PlaybookAction(
            "Reproduce with a failing request",
            "Use the evidence lines and trace IDs to reproduce the error in a safe environment.",
            "low",
        ),
        PlaybookAction(
            "Check recent changes",
            "Review deployments and configuration changes before the first error.",
            "low",
        ),
    ),
)


def playbook_for(category: IssueCategory) -> Playbook:
    return PLAYBOOKS.get(category, _GENERIC)


def prerequisites_for(category: IssueCategory) -> list[str]:
    return [*_COMMON_PREREQS, *playbook_for(category).prerequisites]


# ------------------------------------------------------------------ danger detection
_DANGEROUS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(p, re.IGNORECASE), reason)
    for p, reason in (
        (r"\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r", "recursive forced file deletion"),
        (r"\bkubectl\s+delete\b", "deletes Kubernetes resources"),
        (
            r"\bkubectl\s+(rollout\s+(undo|restart)|scale|set\s+(image|resources|env))\b",
            "changes a running Kubernetes workload",
        ),
        (r"\bhelm\s+(uninstall|delete|rollback|upgrade)\b", "changes a Helm release"),
        (r"\bterraform\s+(apply|destroy)\b", "changes infrastructure"),
        (r"\b(drop|truncate)\s+(table|database|schema)\b", "destroys database objects"),
        (
            r"\bdelete\s+from\b|\balter\s+table\b|\bupdate\s+\w+\s+set\b",
            "modifies production data/schema",
        ),
        (r"pg_terminate_backend|pg_cancel_backend", "terminates database sessions"),
        (
            r"\b(systemctl|service)\s+\S*\s*(stop|restart)\b|\b(reboot|shutdown)\b",
            "restarts/stops services or hosts",
        ),
        (r"\bkill\s+-9\b|\bpkill\b", "kills processes"),
        (r"\biptables\b|deny-rule|security-group", "changes network access rules"),
        (r"\bfind\b.*-delete\b", "bulk file deletion"),
        (r"\bgit\s+push\s+.*--force\b", "rewrites remote history"),
        (r"\bchmod\s+(-R\s+)?777\b", "weakens file permissions"),
        (r"\baws\s+\S+\s+(delete|terminate|remove)-", "deletes cloud resources"),
        # Prose descriptions of production changes (when no command is given).
        (
            r"\b(roll(ing)?[ -]?back|redeploy|re-deploy|restart(ing)?|fail ?over|scal(e|ing) (up|down|out|in))\b",
            "changes a production service (rollback/redeploy/restart/failover/scaling)",
        ),
        (
            r"\b(deploy(ing)?|apply(ing)?|push(ing)?) (a |the )?(fix|patch|hotfix|change|config)",
            "deploys a change to production",
        ),
    )
)


def danger_reason(*texts: str | None) -> str | None:
    blob = " ".join(t for t in texts if t)
    for pattern, reason in _DANGEROUS:
        if pattern.search(blob):
            return reason
    return None
