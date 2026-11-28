# Runbook: Database connection timeouts and pool exhaustion (HikariCP / PostgreSQL)

Applies to: order-service, inventory-service and any JVM service using HikariCP against PostgreSQL.

## Symptoms
- "Connection is not available, request timed out after 3000ms"
- "Connection pool exhausted", rising `waiting` threads, `active` equal to maximumPoolSize
- Upstream gateways returning 503 for the affected service

## Diagnosis
1. Check database health: `select count(*), state from pg_stat_activity group by state;`
   If total connections are near `max_connections`, the database itself is saturated.
2. Find long-running queries holding connections:
   `select pid, now()-query_start as age, state, left(query,80) from pg_stat_activity where state <> 'idle' order by age desc;`
3. Check for lock contention: `select * from pg_locks where not granted;`
4. Compare HikariCP maximumPoolSize x replica count with the database max_connections budget.

## Mitigation
- If a single runaway query blocks the pool, terminate it with `pg_terminate_backend(pid)` (requires approval).
- Do NOT simply raise maximumPoolSize: with 3 replicas x 50 connections you exceed the 120 max_connections budget
  of orders-db and make the outage worse.
- If the database failed over, restart pods only after DNS for orders-db.internal points at the new primary.

## Prevention
- Set statement_timeout=5s for OLTP roles; add missing indexes found in slow query log.
- Alert on Hikari pending threads > 10 for 2 minutes.
