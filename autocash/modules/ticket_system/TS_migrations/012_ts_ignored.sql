-- TS: «закрыто игнором» and the deposit 30+ (customer 2026-12-02, D-TS-14 / D-AS-17).
--   ignored: the player was silent 2 h (after the extra question, or while asked the ID / the code / the receipt):
--     the appeal is closed (not open), but a message within 24 h opens it again (reopens + 1); after 24 h it is
--     closed for good (done when it was decided, cancelled otherwise).
ALTER TABLE ts_appeals DROP CONSTRAINT ts_appeals_status_check;
ALTER TABLE ts_appeals ADD CONSTRAINT ts_appeals_status_check CHECK (status IN (
    'new', 'in_progress', 'waiting_casher', 'waiting_player', 'multi', 'unknown_ticket',
    'done', 'cancelled', 'double', 'reject', 'ignored'));
DROP INDEX ts_appeals_one_open;
ALTER TABLE ts_appeals DROP COLUMN is_open;
ALTER TABLE ts_appeals
    ADD COLUMN is_open boolean GENERATED ALWAYS AS (status NOT IN ('done', 'cancelled', 'double', 'reject', 'ignored'))
        STORED,
    ADD COLUMN reopens int NOT NULL DEFAULT 0;
CREATE UNIQUE INDEX ts_appeals_one_open ON ts_appeals (tg_id) WHERE is_open;
CREATE INDEX ts_appeals_ignored ON ts_appeals (tg_id, closed_at) WHERE status = 'ignored';

INSERT INTO ts_stages (code, category, title, waits_player, step) VALUES
    ('R-open',  NULL,      'игрок вернулся после игнора: заявка обращения снова', false, 2),
    ('D-stuck', 'deposit', 'депозит завис (25+ мин от чека): «Ускорим ваше зачисление», кассиру — проверить', false, 4);
INSERT INTO ts_case_types (code, category, title, class) VALUES
    ('Депозит 30+', 'deposit', 'депозит без ✅ и ❌, от чека 25 минут и больше', 'problem');
