-- TS: the consultations (customer 2026-12-02, D-TS-13 / D-AS-16). The decision of a consultation and the stages the
-- operator moves an appeal to with his phrases; the types of the consultations (a single list of cases comes later).
--   regulations: a deposit is credited within 30 min of its receipt, a withdrawal is paid within 48 h of its ✅.
INSERT INTO ts_stages (code, category, title, waits_player, step) VALUES
    ('D-wait',   'deposit',    'депозит без ✅, от чека меньше 30 мин: фактаж и инструкция', false, 5),
    ('D-solved', 'deposit',    'депозит в успехе: фактаж', false, 5),
    ('W-how',    'withdrawal', 'как вывести: фактаж и инструкция', false, 5),
    ('O-work',   NULL,         'оператор взял в работу', false, 3),
    ('O-hold',   NULL,         'оператор ждёт кассу (холд)', false, 4),
    ('O-solved', NULL,         'оператор дал решение', false, 5);

ALTER TABLE ts_case_types ADD COLUMN class text;  -- consultation / problem; NULL: the old types (problems)
UPDATE ts_case_types SET class = 'problem';
INSERT INTO ts_case_types (code, category, title, class) VALUES
    ('Депозит до 30 мин', 'deposit',    'депозит без ✅, от чека меньше 30 минут', 'consultation'),
    ('Депозит успех',     'deposit',    'депозит в успехе', 'consultation'),
    ('Вывод до 48 ч',     'withdrawal', 'вывод не оплачен полностью, от ✅ меньше 48 часов', 'consultation'),
    ('Как вывести',       'withdrawal', 'как вывести', 'consultation'),
    ('Вывод финал',       'withdrawal', 'вывод оплачен полностью', 'consultation');
