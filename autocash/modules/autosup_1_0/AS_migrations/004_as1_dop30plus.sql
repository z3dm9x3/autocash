-- Autosup 1.0: the case DOP>30 - a deposit not credited 30 min after the receipt (customer 2026-12-07, D-AS-32).
--
-- DOP-STATUS gt30, or the watching of DOP<30 at the end of its 30 min (AS_engine.watch) -> the case type DOP>30:
--   DOP>30-START (4) «Направляю вашу заявку на ускорение, ожидайте зачисления» to the player, push 1 to the kassa
--                    (an answer to the receipt card: cashiers tagged, «Проверьте заявку <Deposit ID>\n<MelID>»);
--   DOP>30-HOLD  (4) the hold (РО, the waiting mode): the player writes -> a phrase of the pool РО (random, never
--                    twice in one appeal), the first 15 min after the start, the second 30 min after the first, then
--                    every hour; every phrase - one more push to the kassa (2nd «Нужно что-то запросить у игрока?»,
--                    3rd and on «Игрок повторно обращается по заявке …, проверьте»); after the 3rd phrase -
--                    «обращение повисло» in logs. ✅ of the deposit -> DOP>30-DONE; ❌ / cancel -> the operator;
--   DOP>30-DONE  (5) «Ваш депозит успешно зачислен, спасибо за ожидание» in the working hours of the account
--                    (else in the morning), then the extra question MORE.

INSERT INTO as1_case_types (code, category, level, class, title) VALUES
    ('DOP>30', 'DOP', 'exact', 'problem', 'Депозит больше 30 минут');

INSERT INTO as1_stages (code, step, case_type, title, action, params, expect, timeout_s, wait_s) VALUES
    ('DOP>30-START', 4, 'DOP>30', 'холд: заявка на ускорение — игроку и кассе', 'escalate',
        '{"text": "Направляю вашу заявку на ускорение, ожидайте зачисления", "kassa": ["Проверьте заявку {deposit}\n{mel}", "Нужно что-то запросить у игрока?\n{mel}", "Игрок повторно обращается по заявке {deposit}, проверьте"]}',
        NULL, NULL, NULL),
    ('DOP>30-HOLD',  4, 'DOP>30', 'холд (РО): ждём ✅, игроку — фразы пула РО, кассе — пуши', 'hold',
        '{"pool": "RO", "gaps_min": [15, 30, 60], "hung_after": 3, "kassa_stage": "DOP>30-START"}',
        'any', NULL, NULL),
    ('DOP>30-DONE',  5, 'DOP>30', 'решение: депозит зачислен (в рабочее время аккаунта)', 'send_open',
        '{"text": "Ваш депозит успешно зачислен, спасибо за ожидание"}', NULL, NULL, NULL);

INSERT INTO as1_transitions (stage, result, next_stage, close, set_category, set_case_type) VALUES
    ('DOP-STATUS',   'gt30',      'DOP>30-START', NULL, NULL, 'DOP>30'),
    ('DOP>30-START', 'sent',      'DOP>30-HOLD',  NULL, NULL, NULL),
    ('DOP>30-HOLD',  'success',   'DOP>30-DONE',  NULL, NULL, NULL),
    ('DOP>30-HOLD',  'rejected',  'HANDOVER',     NULL, NULL, NULL),
    ('DOP>30-HOLD',  'cancelled', 'HANDOVER',     NULL, NULL, NULL),
    ('DOP>30-DONE',  'sent',      'MORE',         NULL, NULL, NULL),
    ('DOP>30-DONE',  'timer',     'DOP>30-DONE',  NULL, NULL, NULL);

-- ---- the pools of phrases --------------------------------------------------------------------------------------
-- RO - the phrases of the waiting (the hold): one at random, never twice in one appeal (while there are unused).
CREATE TABLE as1_phrases (
    pool  text NOT NULL,
    text  text NOT NULL,
    PRIMARY KEY (pool, text)
);
INSERT INTO as1_phrases (pool, text) SELECT 'RO', unnest(ARRAY[
    'Уже работаю по вашей заявке, ожидайте',
    'Ваш вопрос уже в работе, делаю все, чтобы ускорить решение',
    'Заявка на контроле, как только будет результат — сразу сообщу',
    'Продолжаю работать по вашей заявке, ожидайте, пожалуйста',
    'Ваша заявка в приоритете, ускоряю зачисление',
    'Держу вашу заявку на контроле, скоро вернусь с ответом',
    'Уже связался с кассой, ожидаем подтверждения',
    'Работаем над вашей заявкой, осталось совсем немного',
    'Ваш вопрос не забыт, делаю все возможное для скорейшего зачисления',
    'Заявка в работе, сообщу сразу, как только средства поступят',
    'Ожидаем ответа кассы, ваша заявка уже на ускорении',
    'Слежу за вашей заявкой, ожидайте, пожалуйста, зачисления',
    'Понимаю ваше ожидание, заявка уже в работе',
    'Вопрос в процессе решения, скоро всё будет готово']);
