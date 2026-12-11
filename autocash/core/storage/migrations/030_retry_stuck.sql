-- One time (TZ-04, step 5): module processing stuck in 'waiting' after MODULE_TIMEOUT / MODULE_ERROR goes back to work
-- as a planned repeat a minute after the start (attempt 0: the repeats of the module still follow). On 2026-12-11:
-- role_manager 23 (contacts, D-RM-30 removed the Telegram call that timed out), autosup_1_0 1 (its migration keeps it
-- failed: older than a day, the player is not answered again).
UPDATE trace_inbound i SET status = 'in_progress', reason_code = NULL, finished_at = NULL
FROM trace_module t
WHERE t.trace_id = i.trace_id AND t.status = 'waiting' AND t.reason_code IN ('MODULE_TIMEOUT', 'MODULE_ERROR')
  AND i.status = 'waiting';
UPDATE trace_module SET status = 'retry', attempt = 0, retry_at = now() + interval '60 seconds', finished_at = NULL,
                        stuck_at = NULL, stuck_stage = NULL
WHERE status = 'waiting' AND reason_code IN ('MODULE_TIMEOUT', 'MODULE_ERROR');
