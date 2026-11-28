# Runbook: High memory utilization (>95%) and long GC pauses

## Symptoms
- Memory utilization above 95% of the container limit, GC pauses of several seconds
- Throughput drops; dependent services (e.g. search-api) report delayed index refresh

## Diagnosis
1. `kubectl top pod -l app=<service>` and the memory dashboard: is usage climbing steadily (leak) or tracking load?
2. Capture a heap histogram: `jcmd <pid> GC.class_histogram | head -30`.
3. For search-indexer, the in-memory document cache is the usual culprit when ingest rate exceeds eviction.

## Mitigation
- Reduce `indexer.cache.max_size` or pause bulk ingestion to let eviction catch up.
- Temporarily raise the memory limit (requires approval) and keep -Xmx at 75% of the container limit.

## Validation
- Memory below 80% and GC pauses under 200 ms for 15 minutes.
