-- OBX fuse (D-OBX-14): a FloodWait lowers the limits for a window (outbox.fuse_window_s) in steps down to
-- outbox.fuse_floor; a window without a FloodWait gives them back. The window and the mark "a FloodWait came in it".

ALTER TABLE obx_account_limits
    ADD COLUMN window_until timestamptz,
    ADD COLUMN flooded      boolean NOT NULL DEFAULT false;