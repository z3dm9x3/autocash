-- Autosup 1.0 (customer 2026-12-08, D-AS-39): «средства / деньги не поступили» without a word of a deposit or a
-- withdrawal - the pseudo-category MONEY: Autosup asks «депозит или вывод?»; with DOP or WW in the same text MONEY
-- does not count (AS_directory.topic). From the dialogs of 08.12: «Результата ноль, средства так и не поступили»,
-- «Где деньги», «Деньги так и не пришли».
INSERT INTO as1_categories (code, title) VALUES ('MONEY', 'Деньги: депозит или вывод');

INSERT INTO as1_triggers (category, name, pattern, media, unless) VALUES
    ('MONEY', 'money.not_came',
     '(средств|деньг|деньж|денег|бабк|оплат\w* не)[^.?!\n]{0,30}(?<![а-яё])не\s*(пришл|приш[её]л|поступ|зачисл|дошл|дош[её]л|вернул)|(?<![а-яё])не\s*(пришл|приш[её]л|поступ|зачисл|дошл)\w*[^.?!\n]{0,30}(средств|деньг|денег)|где\s+(мои\s+|же\s+)?(деньг|денег|средств)|результат\w*\s+ноль',
     NULL, NULL);

INSERT INTO as1_stages (code, step, case_type, title, action, params, expect, timeout_s, wait_s) VALUES
    ('ASK-DOPWW', 2, NULL, 'уточнение: «депозит или вывод?»', 'ask',
        '{"text": "Подскажите, речь о депозите или о выводе?"}', 'topic', 7200, NULL);

INSERT INTO as1_transitions (stage, result, next_stage, close, set_category, set_case_type) VALUES
    ('GREET',     'MONEY', 'ASK-DOPWW', NULL, NULL, NULL),
    ('ASK-TOPIC', 'MONEY', 'ASK-DOPWW', NULL, NULL, NULL),
    ('SORT',      'MONEY', 'ASK-DOPWW', NULL, NULL, NULL),
    ('ASK-DOPWW', 'DOP',     'DOP-FIND', NULL, 'DOP', 'DOP-GEN'),
    ('ASK-DOPWW', 'WW',      'WW-FIND',  NULL, 'WW',  'WW-GEN'),
    ('ASK-DOPWW', 'timeout', NULL, 'ignored', NULL, NULL),
    ('ASK-DOPWW', '*',       'HANDOVER', NULL, NULL, NULL);
