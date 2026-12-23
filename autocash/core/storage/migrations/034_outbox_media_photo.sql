-- Outbox (D-OBX-21): the media of another message (media_chat_id / media_msg_id) goes as a photo: a picture that was
-- posted as a file is read and uploaded again as a photo.
ALTER TABLE outbound_tasks ADD COLUMN IF NOT EXISTS media_as_photo boolean NOT NULL DEFAULT false;
