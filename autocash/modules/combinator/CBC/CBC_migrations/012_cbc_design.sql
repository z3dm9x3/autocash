-- CBC (D-CBC-19, 2026-12-23): «Актуал матч» - pictures taken from the files of the group with the role cbc_design.
-- One row per file name: once used by a send the name is banned for good, the row stays when its picture is deleted.
CREATE TABLE cbc.design_files (
    id          bigserial PRIMARY KEY,
    name        text NOT NULL UNIQUE,             -- the file name in lower case
    file_name   text NOT NULL,
    series      text NOT NULL,                    -- RUCASH | VIP (CBC_design.SERIES)
    media_ref   text,                             -- the document of Telegram: the same for every account
    posted_at   timestamptz NOT NULL,
    pic_id      int REFERENCES cbc.pics (id) ON DELETE SET NULL,  -- its picture (the card in cbcdb is a photo)
    used_run    bigint,                           -- the run that used it, for its send of `used_for`
    used_for    timestamptz,
    used_at     timestamptz,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX design_files_series ON cbc.design_files (series, posted_at DESC);

ALTER TABLE cbc.runs ADD COLUMN pic_src text;     -- the series: the picture is chosen at every send
