-- Outbox: a send with its formatting as is and with the media of another message (D-CBC-3, D-CBC-5).
-- entities: Telethon entity dicts; when set, `text` is plain and goes with them (custom emoji survive).
-- media_chat_id / media_msg_id: the picture / file of that message goes with `text` as its caption.

ALTER TABLE outbound_tasks
    ADD COLUMN entities      jsonb,
    ADD COLUMN media_chat_id bigint,
    ADD COLUMN media_msg_id  bigint;
