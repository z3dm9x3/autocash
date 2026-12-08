-- Autosup 1.0: the withdrawal cases (customer 2026-12-08, D-AS-35) - HOW2WW «как вывести», WW<48 (✅ less than 48 h
-- ago: the factage, watched to the end of the 48 h), WW>48 (48 h from ✅ and not paid: the hold РО with the pushes to
-- the kassa every hour). The withdrawal is found by its 4-sign code with the player (TS_codes, D-TS-5); «paid» is
-- orders_paid (the requisites of the withdrawal were paid in full, D-ORDERS-16).

-- ---- HOW2DOP: «не» only as a word («мне получить» is not «не получить») -------------------------------------------
UPDATE as1_triggers SET unless = '(?<![а-яё])не\s*(пришл|приш[её]л|зачисл|мог|получ|выход|работ|вид)|немог|долго|ждать|жду|ожида|статус|ускор|завис|отмен|отклон|когда|сколько|вывод|вывест|вывел|выплат|через как\w* касс|какую касс|заявк|#\s?\d|верн|блок|пропал|где мо[йиё]|не туда|ошиб|чек|максим|лимит|(?<![а-яё])дела(?![а-яё])|не\s*да[её]т|бонус|промо' WHERE name = 'case.how2dop';

INSERT INTO as1_case_types (code, category, level, class, title) VALUES
    ('HOW2WW', 'WW', 'exact', 'consultation', 'Как вывести'),
    ('WW<48',  'WW', 'exact', 'consultation', 'Вывод до 48 часов'),
    ('WW>48',  'WW', 'exact', 'problem',      'Вывод больше 48 часов');

-- From the dialogs (2026-11-04 … 12-07): «а как теперь вывести выигрыш?», «Как мне получить код вывода?», «Хочу
-- вывести деньги», «Что делать, как выводить?», «где находится раздел «запросы на вывод»» … and not: «где мой вывод»,
-- «что с моим выводом», «как долго ждать вывода», «можно вывод ускорить», «хочу отменить вывод», «хочу узнать по
-- поводу вывода», «первый раз хочу вывести через кассира …».
INSERT INTO as1_triggers (category, name, pattern, media, unless, case_type) VALUES
    ('WW', 'case.how2ww', '(как|каким образом|хочу|хотел\w*|можно|могу|подскаж\w*|расскаж\w*|объясни\w*|научи\w*)[^.?!\n]{0,25}(вывест|выводить|снять деньги|снять выигр)|(как|где)[^.?!\n]{0,20}(получить|взять|найти)\s+код\w*\s+вывод|раздел\w*\s+\W?запрос\w* на вывод|инструкц\w*[^.?!\n]{0,20}вывод|как\s+(сделать|оформить|создать)\s+(заявку\s+на\s+)?вывод', NULL, '(?<![а-яё])не\s*(пришл|приш[её]л|поступ|зачисл|мог|получ|выход|работ|вид)|долго|ждать|жду|ожида|статус|ускор|завис|отмен|когда|сколько|что\s+с\s|где\s+мо|этап|стади|узнать|по поводу|какую касс|через что|блок|верн|деп|попол|частями|кассир|крипт', 'HOW2WW');

INSERT INTO as1_stages (code, step, case_type, title, action, params, expect, timeout_s, wait_s) VALUES
    ('HOW2WW-INSTR', 5, 'HOW2WW', 'решение: инструкция к выводу (без поиска заявки)', 'send',
        '{"text": "Для создания заявки на вывод:\n1. На сайте перейдите в раздел «Выводы» и выберите метод CБП TG.\n2. Укажите город (в большинстве случаев — Москва) и выберите ту же кассу, через которую ранее производилось пополнение.\n3. Введите сумму и подтвердите операцию с помощью кода подтверждения из SMS.\n4. После создания заявки в личном кабинете (в разделе Запросы на вывод) она будет на модерации. Примерно через 15 минут станет доступна кнопка «Получить код».\n5. Нажмите на неё и скопируйте код вывода.\n6. В боте @mbkassa_rucash_bot нажмите кнопку «Вывести», выберите ту же кассу, что и на сайте (вы ее можете увидеть в сообщение с кодом на сайте), и введите 4-х буквенный код вывода"}', NULL, NULL, NULL),
    ('WW-FIND',      3, 'WW-GEN', 'поиск вывода по коду', 'find_withdrawal', '{}', NULL, NULL, NULL),
    ('WW-ASK-CODE',  2, 'WW-GEN', 'уточнение: запрос кода вывода', 'ask',
        '{"text": "Пришлите ваш четырехзначный код вывода"}', 'any', 7200, NULL),
    ('WW-FIND-CODE', 3, 'WW-GEN', 'поиск вывода по присланному коду', 'find_withdrawal', '{}', NULL, NULL, NULL),
    ('WW-STATUS',    3, 'WW-GEN', 'проверка вывода: ✅, время от ✅, оплата', 'withdrawal_status',
        '{"hours": 48, "watch": true}', NULL, NULL, NULL),
    ('WW<48-FACT',   5, 'WW<48', 'решение: фактаж о сроке вывода', 'send',
        '{"text": "Ваша заявка на вывод находится в обработке. Время ожидания зачисления - до 48 часов"}',
        'done', NULL, 300),
    ('WW>48-START',  4, 'WW>48', 'холд: вывод на ускорение — игроку и кассе', 'escalate',
        '{"text": "Информацию в кассу уже передали, с нашей стороны делаем всё, чтобы ускорить выплату. Ожидайте, вернусь с ответом", "kassa": ["Проверьте заявку {code}\n{mel}", "Были ли выплаты по заявке {code}?\n{mel}", "Игрок повторно обращается по заявке {code}, проверьте"]}',
        NULL, NULL, NULL),
    ('WW>48-HOLD',   4, 'WW>48', 'холд (РО): ждём выплату, игроку — фразы пула РО, кассе — пуши', 'hold',
        '{"pool": "RO", "gaps_min": [60], "hung_after": 3, "kassa_stage": "WW>48-START"}', 'any', NULL, NULL),
    ('WW>48-DONE',   5, 'WW>48', 'решение: вывод выплачен (в рабочее время аккаунта)', 'send_open',
        '{"text": "Успешно зачислено вам на карту, проверьте"}', NULL, NULL, NULL);

-- WW no longer goes to the operator at once: the search of the withdrawal.
UPDATE as1_transitions SET next_stage = 'WW-FIND' WHERE result = 'WW' AND stage IN ('GREET', 'ASK-TOPIC', 'SORT');

INSERT INTO as1_transitions (stage, result, next_stage, close, set_category, set_case_type) VALUES
    ('GREET',     'HOW2WW', 'HOW2WW-INSTR', NULL, 'WW', 'HOW2WW'),
    ('ASK-TOPIC', 'HOW2WW', 'HOW2WW-INSTR', NULL, 'WW', 'HOW2WW'),
    ('SORT',      'HOW2WW', 'HOW2WW-INSTR', NULL, 'WW', 'HOW2WW'),
    ('HOW2WW-INSTR', 'sent', 'MORE', NULL, NULL, NULL),
    ('WW-FIND', 'found',     'WW-STATUS',   NULL, NULL, NULL),
    ('WW-FIND', 'no_code',   'WW-ASK-CODE', NULL, NULL, NULL),
    ('WW-FIND', 'not_found', 'HANDOVER',    NULL, NULL, NULL),
    ('WW-ASK-CODE', 'reply',   'WW-FIND-CODE', NULL, NULL, NULL),
    ('WW-ASK-CODE', 'timeout', NULL, 'ignored', NULL, NULL),
    ('WW-FIND-CODE', 'found', 'WW-STATUS', NULL, NULL, NULL),
    ('WW-FIND-CODE', '*',     'HANDOVER',  NULL, NULL, NULL),
    ('WW-STATUS', 'lt48', 'WW<48-FACT',  NULL, NULL, 'WW<48'),
    ('WW-STATUS', 'gt48', 'WW>48-START', NULL, NULL, 'WW>48'),
    ('WW-STATUS', '*',    'HANDOVER',    NULL, NULL, NULL),  -- paid / ❌ / no ✅ yet: the cases are not built
    ('WW<48-FACT', 'timer', 'MORE', NULL, NULL, NULL),
    ('WW<48-FACT', 'done',  'BYE',  NULL, NULL, NULL),
    ('WW<48-FACT', 'reply', 'MORE', NULL, NULL, NULL),
    ('WW>48-START', 'sent',      'WW>48-HOLD', NULL, NULL, NULL),
    ('WW>48-HOLD',  'success',   'WW>48-DONE', NULL, NULL, NULL),
    ('WW>48-HOLD',  'rejected',  'HANDOVER',   NULL, NULL, NULL),
    ('WW>48-HOLD',  'cancelled', 'HANDOVER',   NULL, NULL, NULL),
    ('WW>48-DONE',  'sent',      'MORE',       NULL, NULL, NULL),
    ('WW>48-DONE',  'timer',     'WW>48-DONE', NULL, NULL, NULL);
