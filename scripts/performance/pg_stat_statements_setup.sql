-- SEREVA BANK / PostgreSQL 16+ query observability bootstrap.
-- 1) A DBA must add pg_stat_statements to shared_preload_libraries in the
--    managed service parameter group or postgresql.conf, preserving any
--    existing preload libraries, then perform the provider-approved restart.
-- 2) Run this file while connected to the SEREVA application database.
-- This file does not reset statistics or alter business data.
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- Top statements by total execution time (aggregate workload cost).
SELECT queryid, calls,
       round(total_exec_time::numeric, 2) AS total_exec_ms,
       round(mean_exec_time::numeric, 2) AS mean_exec_ms,
       rows,
       shared_blks_hit,
       shared_blks_read,
       left(regexp_replace(query, '\s+', ' ', 'g'), 500) AS normalized_query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 25;

-- Top statements by average execution time (individual latency candidates).
SELECT queryid, calls,
       round(mean_exec_time::numeric, 2) AS mean_exec_ms,
       round(max_exec_time::numeric, 2) AS max_exec_ms,
       rows,
       left(regexp_replace(query, '\s+', ' ', 'g'), 500) AS normalized_query
FROM pg_stat_statements
WHERE calls >= 10
ORDER BY mean_exec_time DESC
LIMIT 25;
