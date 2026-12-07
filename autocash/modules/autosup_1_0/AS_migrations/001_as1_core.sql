-- Autosup 1.0 (AS_manifest.md, D-AS-28): the structure of an appeal - category, case type, stage, the 7 steps of the
-- map - lives here, in the directories; the code is the engine of the stages and the set of their actions.
-- A stage = an action + the waiting for its result; a transition = (stage, result) -> the next stage, and what it sets.

-- ---- directories ------------------------------------------------------------------------------------------------
CREATE TABLE as1_categories (
    code   text PRIMARY KEY,
    title  text NOT NULL
);
INSERT INTO as1_categories (code, title) VALUES
    ('N/A',   'не определена'),
    ('DOP',   'Депозит'),
    ('WW',    'Вывод'),
    ('PROMO', 'Промо'),
    ('BLOCK', 'Блокировки'),
    ('OTHER', 'Общие');

-- The case type: N/A -> «<Категория> Общее» (general) -> exact. The category «Общие» has no general type.
CREATE TABLE as1_case_types (
    code      text PRIMARY KEY,
    category  text NOT NULL REFERENCES as1_categories (code),
    level     text NOT NULL CHECK (level IN ('none', 'general', 'exact')),
    class     text CHECK (class IN ('consultation', 'problem')),  -- of an exact type
    title     text NOT NULL
);
INSERT INTO as1_case_types (code, category, level, class, title) VALUES
    ('N/A',       'N/A',   'none',    NULL,           'не определён'),
    ('DOP-GEN',   'DOP',   'general', NULL,           'Депозит Общее'),
    ('WW-GEN',    'WW',    'general', NULL,           'Вывод Общее'),
    ('PROMO-GEN', 'PROMO', 'general', NULL,           'Промо Общее'),
    ('BLOCK-GEN', 'BLOCK', 'general', NULL,           'Блок Общее'),
    ('DOP<30',    'DOP',   'exact',   'consultation', 'Депозит меньше 30 минут');

CREATE TABLE as1_steps (
    step   int  PRIMARY KEY,
    title  text NOT NULL
);
INSERT INTO as1_steps (step, title) VALUES
    (1, 'Приветствие'), (2, 'Уточнение'), (3, 'Работа по обращению'), (4, 'Холд'), (5, 'Решение'),
    (6, 'Доп. вопрос'), (7, 'Завершение');

-- A stage: the action on entering (AS_engine.ACTIONS) and the waiting for its result:
--   expect     - how a reply of the player is read (topic / done / any); NULL: replies are only stored;
--   timeout_s  - no reply this long -> the result «timeout»;
--   wait_s     - a timer: this long after entering -> the result «timer»;
--   case_type  - the type the stage belongs to; NULL - a common stage of every type.
CREATE TABLE as1_stages (
    code       text    PRIMARY KEY,
    step       int     NOT NULL REFERENCES as1_steps (step),
    case_type  text    REFERENCES as1_case_types (code),
    title      text    NOT NULL,
    action     text    NOT NULL,
    params     jsonb   NOT NULL DEFAULT '{}',
    expect     text    CHECK (expect IN ('topic', 'done', 'any')),
    timeout_s  float8,
    wait_s     float8
);

-- (stage, result) -> the next stage; or the close of the appeal (done / ignored / new_question - closed as done, the
-- reply opens a new appeal). It may set the category and the case type. result '*' - any other result.
CREATE TABLE as1_transitions (
    stage          text NOT NULL REFERENCES as1_stages (code),
    result         text NOT NULL,
    next_stage     text REFERENCES as1_stages (code),
    close          text CHECK (close IN ('done', 'ignored', 'new_question')),
    set_category   text REFERENCES as1_categories (code),
    set_case_type  text REFERENCES as1_case_types (code),
    PRIMARY KEY (stage, result),
    CHECK ((next_stage IS NULL) <> (close IS NULL))
);

-- The triggers of a category in the messages of the player: a regular expression on the text in lower case (Python
-- `re`), or a media type; `unless` - the same text with this does not count.
CREATE TABLE as1_triggers (
    id        serial PRIMARY KEY,
    category  text   NOT NULL REFERENCES as1_categories (code),
    name      text   NOT NULL UNIQUE,
    pattern   text,
    media     text,
    unless    text,
    CHECK ((pattern IS NULL) <> (media IS NULL))
);

-- ---- appeals ----------------------------------------------------------------------------------------------------
-- status: open - Autosup leads it; operator - handed to a person, Autosup only keeps the messages; closed.
CREATE TABLE as1_appeals (
    id            bigserial   PRIMARY KEY,
    tg_id         bigint      NOT NULL,
    account_id    bigint      NOT NULL,
    category      text        NOT NULL DEFAULT 'N/A' REFERENCES as1_categories (code),
    case_type     text        NOT NULL DEFAULT 'N/A' REFERENCES as1_case_types (code),
    stage         text        NOT NULL REFERENCES as1_stages (code),
    status        text        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'operator', 'closed')),
    close_reason  text,
    fields        jsonb       NOT NULL DEFAULT '{}',
    stage_at      timestamptz NOT NULL DEFAULT now(),
    reply_at      timestamptz,                    -- a reply came: it is read after the silence of the player
    timeout_at    timestamptz,
    timer_at      timestamptz,
    last_msg_at   timestamptz,
    opened_at     timestamptz NOT NULL DEFAULT now(),
    closed_at     timestamptz,
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX as1_appeals_active ON as1_appeals (tg_id, account_id) WHERE status <> 'closed';
CREATE INDEX as1_appeals_due ON as1_appeals (status) WHERE status = 'open';

CREATE TABLE as1_messages (
    appeal_id   bigint      NOT NULL REFERENCES as1_appeals (id),
    msg_id      bigint      NOT NULL,
    msg_date    timestamptz NOT NULL,
    text        text        NOT NULL DEFAULT '',
    media_type  text,
    file_name   text,
    taken_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (appeal_id, msg_id)
);

CREATE TABLE as1_journal (
    id         bigserial   PRIMARY KEY,
    appeal_id  bigint      NOT NULL REFERENCES as1_appeals (id),
    field      text        NOT NULL,              -- stage, category, case_type, status, result
    before     text,
    after      text,
    note       text,
    at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX as1_journal_appeal ON as1_journal (appeal_id, id);

-- ---- the triggers (from the rules of Autosup 0.5) ---------------------------------------------------------------
INSERT INTO as1_triggers (category, name, pattern, media, unless) VALUES
    ('DOP', 'dop.popoln',  'п[оа]п[оа]лн', NULL, NULL),
    ('DOP', 'dop.deposit', 'д[еи]п[оа]з', NULL, 'вносили\s+депозит'),
    ('DOP', 'dop.dep',     '(?<![а-яёa-z0-9])(?:за)?д[еэ]п(?:а|у|ом|е|ы|ов|нул|нула|нули|нуть|ну|ал|ала|али|ать)?(?![а-яёa-z0-9])', NULL, NULL),
    ('DOP', 'dop.zakinul', 'зак[иі]н|закид', NULL, 'код'),
    ('DOP', 'dop.na_igru', 'на\s+игр(?:у|овой)', NULL, NULL),
    ('DOP', 'dop.receipt', '(?<![а-яёa-z0-9])ч[еэ]к(?:а|у|ом|и|ов|е)?(?![а-яёa-z0-9])|квитанц', NULL, NULL),
    ('DOP', 'dop.paid',    'оплатил|оплачен', NULL, NULL),
    ('DOP', 'dop.sent',    'перевел', NULL, NULL),
    ('DOP', 'dop.payment', 'платеж', NULL, NULL),
    ('DOP', 'dop.pdf',     NULL, 'pdf', NULL),
    ('DOP', 'dop.bot',     'переведите\s+точную\s+сумму|заявка\s*#?\s*[\d  ]+\s*создана|epos\s*id|реквизиты\s+для\s+оплаты|метод\s+пополнения|ожидание\s+реквизитов', NULL, NULL),
    ('WW', 'ww.vyvod',     'вывод|вывел|вывест|вывед', NULL, NULL),
    ('WW', 'ww.vyplata',   'выплат', NULL, NULL),
    ('WW', 'ww.vyigrysh',  'выигр[ыи]ш', NULL, NULL),
    ('PROMO', 'promo.promo', 'промо|бонус|фриспин|(?<![а-яёa-z0-9])акци', NULL, NULL),
    ('BLOCK', 'block.block', 'блок|(?<![а-яёa-z0-9])бан(?:а|е|у|ом)?(?![а-яёa-z0-9])', NULL, NULL);

-- ---- the stages ------------------------------------------------------------------------------------------------
INSERT INTO as1_stages (code, step, case_type, title, action, params, expect, timeout_s, wait_s) VALUES
    -- common
    ('GREET',      1, NULL, 'приветствие: ждём, пока игрок допишет, ищем триггеры', 'wait', '{}', 'topic', NULL, NULL),
    ('ASK-TOPIC',  2, NULL, 'уточнение: «Какой у вас вопрос?»', 'ask',
        '{"text": "Какой у вас вопрос?"}', 'topic', 7200, NULL),
    ('HANDOVER',   3, NULL, 'передано оператору', 'handover', '{}', NULL, NULL, NULL),
    ('MORE',       6, NULL, 'доп. вопрос', 'ask', '{"text": "Могу ещё чем-нибудь помочь?"}', 'done', 7200, NULL),
    ('BYE',        7, NULL, 'прощание', 'farewell',
        '{"texts": ["Всегда рад помочь", "Если будут вопросы — обращайтесь, всегда рад помочь", "Обращайтесь при необходимости, на связи"]}',
        NULL, NULL, NULL),
    -- the category Депозит (DOP-GEN): the search of the deposit
    ('DOP-FIND',          3, 'DOP-GEN', 'поиск заявки', 'find_deposit', '{}', NULL, NULL, NULL),
    ('DOP-ASK-RECEIPT',   2, 'DOP-GEN', 'уточнение: запрос чека PDF', 'ask',
        '{"text": "Пришлите чек об оплате в формате PDF"}', 'any', 7200, NULL),
    ('DOP-FIND-RECEIPT',  3, 'DOP-GEN', 'поиск заявки по чеку', 'find_deposit', '{}', NULL, NULL, NULL),
    ('DOP-ASK-NUMBER',    2, 'DOP-GEN', 'уточнение: запрос номера заявки из бота', 'ask',
        '{"text": "Перешлите, пожалуйста, сообщение с номером заявки из бота @mbkassa_rucash_bot («Заявка #…»)"}',
        'any', 7200, NULL),
    ('DOP-FIND-NUMBER',   3, 'DOP-GEN', 'поиск заявки по номеру', 'find_deposit', '{}', NULL, NULL, NULL),
    ('DOP-STATUS',        3, 'DOP-GEN', 'проверка статуса заявки и времени от чека', 'deposit_status',
        '{"minutes": 30}', NULL, NULL, NULL),
    -- DOP<30
    ('DOP<30-FACT',       5, 'DOP<30', 'решение: фактаж о сроках зачисления', 'send',
        '{"text": "Ваша операция на данный момент обрабатывается, скоро будет выполнена. Стандартное время обработки от 1 до 30 минут"}',
        'done', NULL, 300);

-- ---- the transitions -------------------------------------------------------------------------------------------
INSERT INTO as1_transitions (stage, result, next_stage, close, set_category, set_case_type) VALUES
    ('GREET', 'DOP',     'DOP-FIND',  NULL, 'DOP',   'DOP-GEN'),
    ('GREET', 'WW',      'HANDOVER',  NULL, 'WW',    'WW-GEN'),
    ('GREET', 'PROMO',   'HANDOVER',  NULL, 'PROMO', 'PROMO-GEN'),
    ('GREET', 'BLOCK',   'HANDOVER',  NULL, 'BLOCK', 'BLOCK-GEN'),
    ('GREET', 'mixed',   'HANDOVER',  NULL, NULL,    NULL),
    ('GREET', 'none',    'ASK-TOPIC', NULL, NULL,    NULL),
    ('ASK-TOPIC', 'DOP',     'DOP-FIND', NULL, 'DOP',   'DOP-GEN'),
    ('ASK-TOPIC', 'WW',      'HANDOVER', NULL, 'WW',    'WW-GEN'),
    ('ASK-TOPIC', 'PROMO',   'HANDOVER', NULL, 'PROMO', 'PROMO-GEN'),
    ('ASK-TOPIC', 'BLOCK',   'HANDOVER', NULL, 'BLOCK', 'BLOCK-GEN'),
    ('ASK-TOPIC', 'mixed',   'HANDOVER', NULL, NULL,    NULL),
    ('ASK-TOPIC', 'none',    'HANDOVER', NULL, NULL,    NULL),
    ('ASK-TOPIC', 'timeout', NULL,       'ignored', NULL, NULL),
    ('DOP-FIND', 'found',      'DOP-STATUS',      NULL, NULL, NULL),
    ('DOP-FIND', 'no_receipt', 'DOP-ASK-RECEIPT', NULL, NULL, NULL),
    ('DOP-FIND', 'not_found',  'DOP-ASK-NUMBER',  NULL, NULL, NULL),
    ('DOP-ASK-RECEIPT', 'reply',   'DOP-FIND-RECEIPT', NULL, NULL, NULL),
    ('DOP-ASK-RECEIPT', 'timeout', NULL, 'ignored', NULL, NULL),
    ('DOP-FIND-RECEIPT', 'found', 'DOP-STATUS',     NULL, NULL, NULL),
    ('DOP-FIND-RECEIPT', '*',     'DOP-ASK-NUMBER', NULL, NULL, NULL),
    ('DOP-ASK-NUMBER', 'reply',   'DOP-FIND-NUMBER', NULL, NULL, NULL),
    ('DOP-ASK-NUMBER', 'timeout', NULL, 'ignored', NULL, NULL),
    ('DOP-FIND-NUMBER', 'found', 'DOP-STATUS', NULL, NULL, NULL),
    ('DOP-FIND-NUMBER', '*',     'HANDOVER',   NULL, NULL, NULL),
    ('DOP-STATUS', 'lt30', 'DOP<30-FACT', NULL, NULL, 'DOP<30'),
    ('DOP-STATUS', '*',    'HANDOVER',    NULL, NULL, NULL),  -- the other deposit cases are not built yet
    ('DOP<30-FACT', 'timer', 'MORE', NULL, NULL, NULL),
    ('DOP<30-FACT', 'done',  'BYE',  NULL, NULL, NULL),
    ('DOP<30-FACT', 'reply', 'MORE', NULL, NULL, NULL),
    ('MORE', 'done',    'BYE', NULL,           NULL, NULL),
    ('MORE', 'reply',   NULL,  'new_question', NULL, NULL),
    ('MORE', 'timeout', NULL,  'done',         NULL, NULL),
    ('BYE', 'sent',     NULL,  'done',         NULL, NULL);

-- The answers of the player that end the question (expect = done), compared without case and punctuation.
CREATE TABLE as1_answers (
    kind  text NOT NULL,
    text  text NOT NULL,
    PRIMARY KEY (kind, text)
);
INSERT INTO as1_answers (kind, text)
SELECT 'done', unnest(ARRAY['нет', 'неа', 'нет спасибо', 'спасибо', 'спс', 'благодарю', 'спасибо большое', 'ок',
    'окей', 'ok', 'хорошо', 'понял', 'поняла', 'понятно', 'ясно', 'ладно', 'отлично', 'супер', 'пришло', 'все пришло',
    'получил', 'получила', 'все', 'вопросов нет', 'больше нет', 'нет вопросов', 'жду', 'ожидаю', 'буду ждать',
    'благодарю вас', 'спасибо вам', '👍', '+']);
