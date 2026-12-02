-- SEREVA BANK PostgreSQL diagnostics. Read-only unless the operator explicitly
-- runs the VACUUM/ANALYZE statement documented in PERFORMANCE_OPERATIONS.md.

-- Database size and current connection pressure.
SELECT current_database() AS database_name,
       pg_size_pretty(pg_database_size(current_database())) AS database_size;
SELECT state, count(*) AS connections
FROM pg_stat_activity
WHERE datname = current_database()
GROUP BY state ORDER BY connections DESC;

-- Tables that may need statistics refresh / vacuum attention.
SELECT schemaname, relname, n_live_tup, n_dead_tup,
       last_analyze, last_autoanalyze, last_vacuum, last_autovacuum,
       vacuum_count, autovacuum_count
FROM pg_stat_user_tables
ORDER BY n_dead_tup DESC
LIMIT 30;

-- Index size and use. An idx_scan=0 value alone is NOT sufficient evidence
-- for dropping an index: include a representative business cycle and restart
-- / statistics-reset boundaries in the decision.
SELECT schemaname, relname AS table_name, indexrelname AS index_name,
       idx_scan, idx_tup_read, idx_tup_fetch,
       pg_size_pretty(pg_relation_size(indexrelid)) AS index_size
FROM pg_stat_user_indexes
ORDER BY pg_relation_size(indexrelid) DESC
LIMIT 50;

-- Long-running queries and lock waits. Avoid exposing query text to untrusted users.
SELECT pid, usename, state, wait_event_type, wait_event,
       now() - query_start AS query_age,
       left(regexp_replace(query, '\s+', ' ', 'g'), 500) AS query_excerpt
FROM pg_stat_activity
WHERE datname = current_database()
  AND state <> 'idle'
ORDER BY query_start ASC
LIMIT 30;

SHOW autovacuum;
SHOW track_io_timing;
