-- The contract of the drafts of Content (D-AS-53): the test drive looks at the draft of its account before a press.
CREATE VIEW bot_v_content_drafts AS
SELECT tg_id, chat_id, step, target, flow, name, edit_run, updated_at FROM bot_content_drafts;
