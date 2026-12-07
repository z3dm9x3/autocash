-- TS: the map of the handling of a ticket (customer 2026-12-02, D-TS-12): every exact stage belongs to one of the
-- seven general steps of the map; new stages of the decision, the hold, the extra question and the farewell.
--   1 приветствие, 2 уточняющие вопросы, 3 работа по обращению, 4 холд, 5 решение, 6 доп. вопрос, 7 прощание.
CREATE TABLE ts_map (
    step  int  PRIMARY KEY,
    title text NOT NULL
);
INSERT INTO ts_map (step, title) VALUES
    (1, 'приветствие'), (2, 'уточняющие вопросы'), (3, 'работа по обращению'), (4, 'холд'), (5, 'решение'),
    (6, 'доп. вопрос'), (7, 'прощание');

ALTER TABLE ts_stages ADD COLUMN step int REFERENCES ts_map (step);
INSERT INTO ts_stages (code, category, title, waits_player) VALUES
    ('W-solved', 'withdrawal', 'вывод оплачен: чеки игроку, «Успешно зачислено…»', false),
    ('W-wait',   'withdrawal', 'вывод не оплачен полностью, меньше 48 ч от ✅: срок 30 мин – 48 ч', false),
    ('W-hold',   'withdrawal', 'вывод не оплачен, 48 ч от ✅ прошло: холд, работа с кассой', false),
    ('F-more',   NULL,         'доп. вопрос «Могу ещё чем-нибудь помочь?»', true),
    ('F-bye',    NULL,         'прощание: обращение решено', false);
UPDATE ts_stages SET step = CASE
    WHEN code = 'CQ-actual' THEN 1
    WHEN code IN ('C', 'ID', 'W-code', 'W-date', 'W-order', 'D-receipt', 'D-amount', 'D-date', 'D-order') THEN 2
    WHEN code IN ('Q', 'W-check', 'W-ticket', 'WE-permission', 'D-check', 'DE-permission') THEN 3
    WHEN code = 'W-hold' THEN 4
    WHEN code IN ('W-solved', 'W-wait') THEN 5
    WHEN code = 'F-more' THEN 6
    ELSE 7 END;  -- F-bye, CA-closed, CE-timeout
ALTER TABLE ts_stages ALTER COLUMN step SET NOT NULL;
