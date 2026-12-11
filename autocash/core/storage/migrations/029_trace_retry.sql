-- Automatic repeats of a failed module processing (TZ-04, D-QUEUE-1).
-- status 'retry': the module failed, the repeat number `attempt` runs at `retry_at` (finished_at stays NULL: the
-- ordering key of the message stays busy); 'failed': no repeat is left, finished. Repeats survive a restart.
ALTER TABLE trace_module ADD COLUMN IF NOT EXISTS attempt int NOT NULL DEFAULT 0;
ALTER TABLE trace_module ADD COLUMN IF NOT EXISTS retry_at timestamptz;
CREATE INDEX IF NOT EXISTS trace_module_retry ON trace_module (module, retry_at) WHERE status = 'retry';
