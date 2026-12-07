-- AS: the opening of a CA ticket (D-AS-13): an appeal written in the non-working hours of the account.
--   ca        the ticket is held (TS) till the start of the working time (check_at)
--   ca_asked  «Здравствуйте!\nВопрос актуален?» was asked; «нет / спасибо …» -> closed, another answer -> wait
--             (the usual opening, its 5 s from the answer)
--   closed    not actual: the ticket is closed

ALTER TABLE as_openings DROP CONSTRAINT IF EXISTS as_openings_state_check;
ALTER TABLE as_openings ADD CONSTRAINT as_openings_state_check
    CHECK (state IN ('wait', 'c', 'asked_id', 'asked_type', 'flow', 'done', 'ca', 'ca_asked', 'closed'));
CREATE INDEX as_openings_ca ON as_openings (check_at) WHERE state = 'ca';
