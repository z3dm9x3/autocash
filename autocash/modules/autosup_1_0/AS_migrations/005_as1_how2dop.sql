-- Autosup 1.0 (customer 2026-12-08, D-AS-33): the case HOW2DOP «как пополнить», the extra question that hears
-- «не выходит / не получается», the help of the operator («Сейчас помогу разобраться», KPI).

-- ---- a trigger may name the exact case type: it is the result of the sorting (above its category) -------------
ALTER TABLE as1_triggers ADD COLUMN case_type text REFERENCES as1_case_types (code);

INSERT INTO as1_case_types (code, category, level, class, title) VALUES
    ('HOW2DOP', 'DOP', 'exact', 'consultation', 'Как пополнить');

-- Taken from the dialogs of the accounts (2026-11-04 … 12-07): «Расскажите как мне пополнять», «Можно через вас
-- пополнить депозит», «как через тг пополнить теперь?», «Можно сделать пополнение через карты на 350₽», «Получится
-- пополнить», «Типо как пополнить?»… and not: «Сколько можно ждать депозит?», «Как долго пополнение?», «можно как
-- ускорить пополнение #…», «хочу узнать статус пополнения», «не могу пополнить», «через какую кассу я пополнял».
INSERT INTO as1_triggers (category, name, pattern, media, unless, case_type) VALUES
    ('DOP', 'case.how2dop',
     '(как|где|куда|через что|каким образом|можно|могу|могли бы|получится|возможно|хочу|хотел[аи]?|подскаж\w*|расскаж\w*|объясни\w*|научи\w*)[^.?!\n]{0,35}(п[оа]п[оа]лн|деп[ао]з|депн|депат|закин|внести|положить|оплатить|оплачивать)|(п[оа]п[оа]лн\w*|депозит\w*)[^.?!\n]{0,20}(как|можно)(?![а-яё])|инструкц\w*[^.?!\n]{0,20}(деп|попол)',
     NULL,
     'не\s*(пришл|приш[её]л|зачисл|мог|получ|выход|работ|вид)|немог|долго|ждать|жду|ожида|статус|ускор|завис|отмен|отклон|когда|сколько|вывод|вывест|вывел|выплат|через как\w* касс|какую касс|заявк|#\s?\d|верн|блок|пропал|где мо[йиё]|не туда|ошиб|чек|максим|лимит|(?<![а-яё])дела(?![а-яё])|не\s*да[её]т|бонус|промо',
     'HOW2DOP');

-- ---- the stages -------------------------------------------------------------------------------------------------
-- expect = more (the extra question): done («нет, спасибо») / trouble («не выходит», «не получается»: the question is
-- not solved) / yes («да», «есть вопрос») / reply (anything else - a new question).
ALTER TABLE as1_stages DROP CONSTRAINT as1_stages_expect_check;
ALTER TABLE as1_stages ADD CONSTRAINT as1_stages_expect_check
    CHECK (expect IN ('topic', 'done', 'any', 'yes', 'more'));

INSERT INTO as1_stages (code, step, case_type, title, action, params, expect, timeout_s, wait_s) VALUES
    ('HOW2DOP-INSTR', 5, 'HOW2DOP', 'решение: инструкция к пополнению (без поиска заявки)', 'send',
        '{"text": "Вот как можно пополнить счет через бота:\nСейчас зайдите в бота @mbkassa_rucash_bot.\nЗатем нажмите кнопку ПОПОЛНЕНИЕ.\nВыберите удобный способ пополнения.\nВведите сумму пополнения в рублях.\nОжидайте реквизиты для оплаты.\nОплатите по реквизитам нужную сумму.\nОтправьте чек в PDF или скриншотом"}',
        NULL, NULL, NULL),
    ('HELP', 6, NULL, 'нужна помощь оператора: «Сейчас помогу разобраться»', 'send',
        '{"text": "Сейчас помогу разобраться"}', NULL, NULL, NULL);

UPDATE as1_stages SET expect = 'more' WHERE code = 'MORE';

INSERT INTO as1_transitions (stage, result, next_stage, close, set_category, set_case_type) VALUES
    ('GREET',     'HOW2DOP', 'HOW2DOP-INSTR', NULL, 'DOP', 'HOW2DOP'),
    ('ASK-TOPIC', 'HOW2DOP', 'HOW2DOP-INSTR', NULL, 'DOP', 'HOW2DOP'),
    ('SORT',      'HOW2DOP', 'HOW2DOP-INSTR', NULL, 'DOP', 'HOW2DOP'),
    ('HOW2DOP-INSTR', 'sent', 'MORE', NULL, NULL, NULL),
    ('MORE', 'trouble', 'HELP', NULL, NULL, NULL),
    ('MORE', 'yes',     'HELP', NULL, NULL, NULL),
    ('HELP', 'sent',    'HANDOVER', NULL, NULL, NULL);

-- ---- the dictionary: «it does not work» - the question is back -------------------------------------------------
INSERT INTO as1_words (word, norm, note)
SELECT w, 'TROUBLE', 'вопрос не решён' FROM unnest(ARRAY['не выходит', 'не получается', 'не получилось', 'не вышло',
    'не работает', 'не могу', 'не выйдет', 'ничего не выходит', 'ничего не получается', 'все равно не выходит',
    'все равно не получается', 'так и не получилось', 'не понимаю', 'не понял', 'не поняла', 'не понятно',
    'непонятно', 'не помогло', 'нет не получается', 'нет не выходит']) AS w
ON CONFLICT (word) DO NOTHING;
INSERT INTO as1_words (word, norm, note)
SELECT w, 'YES', 'есть ещё вопрос' FROM unnest(ARRAY['есть вопрос', 'есть еще вопрос', 'да есть', 'да есть вопрос',
    'остались вопросы', 'у меня остались вопросы', 'да остались', 'еще вопрос', 'да помогите']) AS w
ON CONFLICT (word) DO NOTHING;
