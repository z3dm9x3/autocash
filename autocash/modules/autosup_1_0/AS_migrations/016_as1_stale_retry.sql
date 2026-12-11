-- One time (TZ-04, step 5): the core migration 030_retry_stuck.sql returned stuck processing to work. A message of a
-- player older than a day is not processed again by AS 1.0 (it would answer the player a day late): it stays failed.
UPDATE trace_inbound i SET status = 'failed', reason_code = t.reason_code, finished_at = now()
FROM trace_module t
WHERE t.trace_id = i.trace_id AND t.module = 'autosup_1_0' AND t.status = 'retry' AND t.attempt = 0
  AND t.queued_at < now() - interval '1 day';
UPDATE trace_module SET status = 'failed', finished_at = now(), retry_at = NULL
WHERE module = 'autosup_1_0' AND status = 'retry' AND attempt = 0 AND queued_at < now() - interval '1 day';
