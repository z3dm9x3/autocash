-- EW: the reports of /endwork sent by themselves (D-AS-26): one per Moscow day and slot (16:45, 22:45).
CREATE TABLE ew_reports (
    day        date        NOT NULL,
    slot       text        NOT NULL,
    account_id bigint      NOT NULL,
    sent_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (day, slot)
);
