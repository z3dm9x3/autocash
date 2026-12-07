-- Autosup 1.0 (customer 2026-12-07, D-AS-31): the dictionary, the return to an order within 24 h, the watching of
-- DOP<30.

-- ---- the dictionary (AS_dictionary.md) --------------------------------------------------------------------------
-- A word or a phrase of a player -> its normal meaning. norm: YES / NO (answers), or a category (DOP, WW, PROMO,
-- BLOCK): a word that names the category. Compared without case, «ё», punctuation and extra spaces.
CREATE TABLE as1_words (
    word  text PRIMARY KEY,
    norm  text NOT NULL,
    note  text
);
INSERT INTO as1_words (word, norm, note)
SELECT w, 'YES', 'согласие' FROM unnest(ARRAY['да', 'дa', 'да да', 'да конечно', 'конечно', 'безусловно', 'разумеется',
    'ага', 'угу', 'ну да', 'именно', 'верно', 'точно', 'так точно', 'она', 'по ней', 'да по ней', 'да она',
    'да по этой', 'по этой', 'эта', 'да эта', 'yes', 'yep', 'йес', '+', '👍', 'да да да']) AS w;
INSERT INTO as1_words (word, norm, note)
SELECT w, 'NO', 'отказ' FROM unnest(ARRAY['нет', 'неа', 'не', 'нет не', 'нет не по ней', 'не по ней', 'не эта',
    'нет другая', 'другая', 'другой вопрос', 'по другой', 'no', 'ноу']) AS w;
INSERT INTO as1_words (word, norm, note)
SELECT w, 'DOP', 'алиас депозита' FROM unnest(ARRAY['депозит', 'деп', 'доп', 'пополнение', 'пополнить', 'пополнил',
    'пополнила', 'закинул', 'закинула', 'оплатил', 'оплатила', 'чек', 'зачисление', 'не зачислили', 'не пришли деньги на баланс']) AS w;
INSERT INTO as1_words (word, norm, note)
SELECT w, 'WW', 'алиас вывода' FROM unnest(ARRAY['вывод', 'вывести', 'вывел', 'вывела', 'выплата', 'выигрыш',
    'снять', 'снятие', 'кешаут', 'кэшаут']) AS w;

-- ---- the return to an order within 24 h (a kind of the extra question) -------------------------------------------
-- The player writes again within 24 h after his appeal with an order was closed by his silence: a new appeal starts
-- at RETURN (it waits until he finishes), then RETURN-ASK «Подскажите, обращаетесь по заявке {order}?».
--   yes  -> RETURN-WORK: the old appeal goes on, as if he answered the extra question «да, остались вопросы» -
--           its category, case type and order come back and the order is checked again;
--   else -> SORT: the usual sorting by every message of the new appeal (those before the question too).
-- expect = yes: the reply is «yes» when it means YES by the dictionary, else «reply».
ALTER TABLE as1_stages DROP CONSTRAINT as1_stages_expect_check;
ALTER TABLE as1_stages ADD CONSTRAINT as1_stages_expect_check CHECK (expect IN ('topic', 'done', 'any', 'yes'));

INSERT INTO as1_stages (code, step, case_type, title, action, params, expect, timeout_s, wait_s) VALUES
    ('RETURN',     1, NULL, 'возврат: ждём, пока игрок допишет (прошлое обращение закрыто тишиной < 24 ч)',
        'wait', '{}', 'any', NULL, NULL),
    ('RETURN-ASK',  6, NULL, 'уточнение финализации: по прошлой заявке?', 'ask',
        '{"text": "Подскажите, обращаетесь по заявке {order}?"}', 'yes', 7200, NULL),
    ('RETURN-WORK', 3, NULL, 'возврат в работу по прошлой заявке', 'restore', '{}', NULL, NULL, NULL),
    ('SORT',        2, NULL, 'сортировка по всем сообщениям обращения', 'classify', '{}', NULL, NULL, NULL);

INSERT INTO as1_transitions (stage, result, next_stage, close, set_category, set_case_type) VALUES
    ('RETURN', 'reply', 'RETURN-ASK', NULL, NULL, NULL),
    ('RETURN-ASK', 'yes',     'RETURN-WORK', NULL,      NULL, NULL),
    ('RETURN-ASK', 'reply',   'SORT',        NULL,      NULL, NULL),
    ('RETURN-ASK', 'timeout', NULL,          'ignored', NULL, NULL),
    ('RETURN-WORK', 'DOP', 'DOP-STATUS', NULL, NULL, NULL),  -- the other categories: no transition -> the operator
    ('SORT', 'DOP',   'DOP-FIND',  NULL, 'DOP',   'DOP-GEN'),
    ('SORT', 'WW',    'HANDOVER',  NULL, 'WW',    'WW-GEN'),
    ('SORT', 'PROMO', 'HANDOVER',  NULL, 'PROMO', 'PROMO-GEN'),
    ('SORT', 'BLOCK', 'HANDOVER',  NULL, 'BLOCK', 'BLOCK-GEN'),
    ('SORT', 'mixed', 'HANDOVER',  NULL, NULL,    NULL),
    ('SORT', 'none',  'ASK-TOPIC', NULL, NULL,    NULL);

-- ---- DOP<30 is watched: 30 min from the receipt the order is checked again (AS_engine.watch) ---------------------
UPDATE as1_stages SET params = '{"minutes": 30, "watch": true}' WHERE code = 'DOP-STATUS';
