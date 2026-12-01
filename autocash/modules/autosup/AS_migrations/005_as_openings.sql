-- AS: the opening of each ticket (D-AS-10, AS_open.py): the first seconds Autosup is silent and collects the
-- ID and the signs of the type, then greets and asks what is missing; the flow of the type begins after that.
--   wait        the first `open_wait_s` (5 s) from the first message of the ticket
--   c           neither an ID nor a type yet: the C-ticket goes on looking for the triggers (its first minute)
--   asked_id    the type is known, the ID was asked («Пришлите ваш ID, чтобы решить ваш вопрос с …»)
--   asked_type  the ID is known, the type was asked («Уточните, … вывода или депозита?»)
--   flow        greeted, the ID and the type known: the flow of the type goes on (WW: AS_ww)
--   done        no flow: a Q ticket
CREATE TABLE as_openings (
    ticket_id  bigint      PRIMARY KEY,          -- ts_tickets.id
    tg_id      bigint      NOT NULL,
    account_id bigint      NOT NULL,
    opened_at  timestamptz NOT NULL,             -- the first message of the ticket
    check_at   timestamptz NOT NULL,             -- opened_at + open_wait_s
    state      text        NOT NULL DEFAULT 'wait'
               CHECK (state IN ('wait', 'c', 'asked_id', 'asked_type', 'flow', 'done')),
    mel_id     text,                             -- the ID the player sent in this ticket
    id_msg     bigint,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX as_openings_due ON as_openings (check_at) WHERE state = 'wait';
CREATE INDEX as_openings_player ON as_openings (tg_id);
