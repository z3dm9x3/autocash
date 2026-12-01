-- FC (D-FC-8): groups switched off by /fc off - their tags are not requests until /fc on.
CREATE TABLE fc_mute (
    chat_id bigint      PRIMARY KEY,
    by_user bigint,
    at      timestamptz NOT NULL DEFAULT now()
);
