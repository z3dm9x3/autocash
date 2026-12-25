-- Autosup 1.5 (D-AS-54): the schema of Autosup 1.0 after its migrations 001-019 in one file, under names of its own. The
-- rows of the directories were taken from a test database with those migrations (AS_test_copy compares them).
-- No appeals are carried over. The appeals themselves are kept by Ticket System; here: the directories, the state of the
-- engine per appeal (as15_runs), its journal, the debug mode, the variants seen by a player.
-- A stage = an action + the waiting for its result; a transition = (stage, result) -> the next stage, and what it sets.

-- ---- directories ------------------------------------------------------------------------------------------------
CREATE TABLE as15_categories (
    code   text PRIMARY KEY,
    title  text NOT NULL
);
INSERT INTO as15_categories (code, title) VALUES
    ('BLOCK', 'Блокировки'),
    ('DOP', 'Депозит'),
    ('MONEY', 'Деньги: депозит или вывод'),
    ('N/A', 'не определена'),
    ('NONTARGET', 'Не целевые'),
    ('OTHER', 'Общие'),
    ('PROMO', 'Промо'),
    ('WW', 'Вывод');

-- The case type: N/A -> «<Категория> Общее» (general) -> exact. The category «Общие» has no general type.
CREATE TABLE as15_case_types (
    code      text PRIMARY KEY,
    category  text NOT NULL REFERENCES as15_categories (code),
    level     text NOT NULL CHECK (level IN ('none', 'general', 'exact')),
    class     text CHECK (class IN ('consultation', 'problem')),  -- of an exact type
    title     text NOT NULL
);
INSERT INTO as15_case_types (code, category, level, class, title) VALUES
    ('BLOCK-KASSA-BOT', 'BLOCK', 'exact', 'problem', 'Заблокирован в боте кассы'),
    ('BLOCK-GEN', 'BLOCK', 'general', NULL, 'Блок Общее'),
    ('DOP-ANTIFRAUD', 'DOP', 'exact', 'problem', 'Касса требует подтверждение перевода: видео, выписку, чек на почту и т. п.'),
    ('DOP-AS-BONUS', 'DOP', 'exact', 'problem', 'Депозит зачислен на бонусный счёт'),
    ('DOP-BANK-STOP', 'DOP', 'exact', 'consultation', 'Банк остановил или отменил перевод'),
    ('DOP-GONE', 'DOP', 'exact', 'consultation', 'Деньги «пропали» с баланса после зачисления'),
    ('DOP-NOPDF', 'DOP', 'exact', 'consultation', 'Нет PDF-чека'),
    ('DOP-OTHER-TG', 'DOP', 'exact', 'consultation', 'Заявка создана с другого Telegram'),
    ('DOP-PART', 'DOP', 'exact', 'problem', 'Зачислено меньше суммы пополнения'),
    ('DOP-PART-OK', 'DOP', 'exact', 'consultation', 'Игроку кажется, что зачислено не всё'),
    ('DOP-RECEIPT', 'DOP', 'exact', 'problem', 'Чек не прикреплён вовремя (заявка отменена) или прикреплён не тот'),
    ('DOP-REFUND', 'DOP', 'exact', 'consultation', 'Хочет вернуть деньги на карту'),
    ('DOP-REJECT-NOREASON', 'DOP', 'exact', 'problem', 'Касса отказала без мотивированной причины'),
    ('DOP-REKV-BAD', 'DOP', 'exact', 'consultation', 'Выданы нерабочие реквизиты'),
    ('DOP-REKV-DIRECT', 'DOP', 'exact', 'consultation', 'Просит реквизиты у поддержки'),
    ('DOP-REKV-MIN', 'DOP', 'exact', 'consultation', 'Нет кассы на его сумму'),
    ('DOP-REKV-SLOW', 'DOP', 'exact', 'consultation', 'Почему долго выдают реквизиты'),
    ('DOP-SUM-LESS', 'DOP', 'exact', 'problem', 'Перевёл меньше суммы заявки'),
    ('DOP-SUM-MORE', 'DOP', 'exact', 'problem', 'Перевёл больше суммы заявки'),
    ('DOP-SUM-WHICH', 'DOP', 'exact', 'consultation', 'Какую сумму платить'),
    ('DOP-TRANSIT', 'DOP', 'exact', 'problem', 'Зачислено не на тот аккаунт'),
    ('DOP-WRONG-REKV', 'DOP', 'exact', 'problem', 'Перевёл не в тот банк / не на те реквизиты'),
    ('DOP<30', 'DOP', 'exact', 'consultation', 'Депозит меньше 30 минут'),
    ('DOP>30', 'DOP', 'exact', 'problem', 'Депозит больше 30 минут'),
    ('HOW2DOP', 'DOP', 'exact', 'consultation', 'Как пополнить'),
    ('DOP-GEN', 'DOP', 'general', NULL, 'Депозит Общее'),
    ('N/A', 'N/A', 'none', NULL, 'не определён'),
    ('BLOCK-BANK-CARD', 'NONTARGET', 'exact', 'consultation', 'Банк блокирует карту игрока из-за переводов (если по депозиту)'),
    ('BLOCK-SITE', 'NONTARGET', 'exact', 'consultation', 'Аккаунт на сайте заблокирован'),
    ('OTHER-AGGR', 'OTHER', 'exact', 'consultation', 'Возражения: «почему так долго», «игнорируете»'),
    ('OTHER-BALANCE', 'OTHER', 'exact', 'consultation', 'Баланс по номеру телефона'),
    ('OTHER-BOT-BROKEN', 'OTHER', 'exact', 'consultation', 'Не работает бот кассы'),
    ('OTHER-CONTACT-BOSS', 'OTHER', 'exact', 'consultation', 'Просит контакт менеджера / человека'),
    ('OTHER-CONTACT-KASSA', 'OTHER', 'exact', 'consultation', 'Просит контакт кассы'),
    ('OTHER-DOMAIN', 'OTHER', 'exact', 'consultation', 'Актуальный домен'),
    ('OTHER-FEE', 'OTHER', 'exact', 'consultation', 'Комиссия банка при пополнении'),
    ('OTHER-FRAUD', 'OTHER', 'exact', 'consultation', 'Жалоба на мошенника'),
    ('OTHER-HOURS', 'OTHER', 'exact', 'consultation', 'Часы работы поддержки'),
    ('OTHER-JOB', 'OTHER', 'exact', 'consultation', 'Вакансия в поддержке'),
    ('OTHER-LANG', 'OTHER', 'exact', 'consultation', 'Пишет не по-русски'),
    ('OTHER-NOTIFY', 'OTHER', 'exact', 'consultation', 'Придёт ли уведомление'),
    ('OTHER-PARTNER', 'OTHER', 'exact', 'consultation', 'Сотрудничество, P2P-панель'),
    ('OTHER-REDIRECT', 'OTHER', 'exact', 'consultation', 'Пришёл по направлению коллеги'),
    ('OTHER-SPEEDUP', 'OTHER', 'exact', 'consultation', 'Просит ускорить выплату или зачисление'),
    ('OTHER-THREAT', 'OTHER', 'exact', 'consultation', 'Угроза жалобой или уходом'),
    ('OTHER-VPN', 'OTHER', 'exact', 'consultation', 'Не пускает на сайт без VPN'),
    ('OTHER-WEEKEND', 'OTHER', 'exact', 'consultation', 'Работают ли кассы в выходные'),
    ('PROMO-CODE-DELAY', 'PROMO', 'exact', 'consultation', 'Почему промокод зачисляется 12 ч'),
    ('PROMO-COMP-ASK', 'PROMO', 'exact', 'consultation', 'Просит фрибет или компенсацию'),
    ('PROMO-COMP-SHORT', 'PROMO', 'exact', 'consultation', 'Компенсация меньше обещанной'),
    ('PROMO-COMP-TERMS', 'PROMO', 'exact', 'consultation', 'Условия фрибета или фриспинов'),
    ('PROMO-COMP-WHERE', 'PROMO', 'exact', 'consultation', 'Где увидеть фрибет'),
    ('PROMO-DEP', 'PROMO', 'exact', 'consultation', 'Не начислен бонус к депозиту'),
    ('PROMO-REF', 'PROMO', 'exact', 'consultation', 'Не начислен бонус за друга'),
    ('PROMO-STORE-CODE', 'PROMO', 'exact', 'consultation', 'Купленный промокод не применился'),
    ('PROMO-TICKET', 'PROMO', 'exact', 'consultation', 'Билеты GOLD / PLATINUM, розыгрыш'),
    ('PROMO-WEEKLY', 'PROMO', 'exact', 'consultation', 'Не начислен еженедельный бонус или кешбек'),
    ('PROMO-WINNER', 'PROMO', 'exact', 'consultation', 'Есть ли он в списке победителей'),
    ('PROMO-GEN', 'PROMO', 'general', NULL, 'Промо Общее'),
    ('HOW2WW', 'WW', 'exact', 'consultation', 'Как вывести'),
    ('WW-2FA', 'WW', 'exact', 'consultation', 'Нет доступа к 2FA'),
    ('WW-48-OR-24', 'WW', 'exact', 'consultation', 'Срок 24 или 48 ч'),
    ('WW-AFTER-48', 'WW', 'exact', 'consultation', 'Что будет после 48 ч'),
    ('WW-BANK-ALERT', 'WW', 'exact', 'consultation', 'После выплаты пришло сообщение от банка'),
    ('WW-CANCEL', 'WW', 'exact', 'consultation', 'Просит отменить вывод'),
    ('WW-CANCEL-PAID', 'WW', 'exact', 'consultation', 'Просит отменить уже выплаченный вывод'),
    ('WW-CANCEL-REST', 'WW', 'exact', 'consultation', 'Просит вернуть остаток на баланс'),
    ('WW-CANCELLED', 'WW', 'exact', 'problem', 'Касса отменила вывод, деньги вернулись на баланс — заявка не выполнена (не вернулись — это WW>48)'),
    ('WW-CITY', 'WW', 'exact', 'consultation', 'Какой город выбрать'),
    ('WW-CURRENCY', 'WW', 'exact', 'consultation', 'Вывод в валюте или криптовалюте'),
    ('WW-MODER', 'WW', 'exact', 'consultation', 'Вопрос о модерации вывода на сайте'),
    ('WW-NO-KASSA', 'WW', 'exact', 'consultation', 'В боте нет кассы для вывода'),
    ('WW-OK-NOT-PAID', 'WW', 'exact', 'consultation', 'Принял «Операция выполнена» за выплату'),
    ('WW-OVER-LIMIT', 'WW', 'exact', 'consultation', 'Нет кассы на его сумму вывода'),
    ('WW-PART-GT48', 'WW', 'exact', 'problem', 'Вывод выплачен частично, с ✅ прошло 48 ч и больше'),
    ('WW-PART-LT48', 'WW', 'exact', 'consultation', 'Вывод выплачен частично, 48 ч ещё не прошли'),
    ('WW-REKV', 'WW', 'exact', 'problem', 'Реквизиты неактуальны: карту заблокировали, нужно сменить реквизит'),
    ('WW-SECOND-OK', 'WW', 'exact', 'consultation', 'Можно ли создать ещё вывод'),
    ('WW-SECURITY', 'WW', 'exact', 'problem', 'Сайт не даёт вывести: «обратитесь в службу безопасности»'),
    ('WW-SENDER-ASKS', 'WW', 'exact', 'consultation', 'Отправитель выплаты просит вернуть часть (выплата пришла полностью)'),
    ('WW-TODAY', 'WW', 'exact', 'consultation', 'Придут ли сегодня'),
    ('WW-VERIF', 'WW', 'exact', 'consultation', 'Верификация, смена данных аккаунта'),
    ('WW-WHERE-CODE', 'WW', 'exact', 'consultation', 'Где взять код вывода'),
    ('WW-WHICH-KASSA', 'WW', 'exact', 'consultation', 'Через какую кассу пополнял'),
    ('WW-WHO-SENT', 'WW', 'exact', 'consultation', 'Кто прислал деньги'),
    ('WW<48', 'WW', 'exact', 'consultation', 'Вывод до 48 часов'),
    ('WW>48', 'WW', 'exact', 'problem', 'Вывод больше 48 часов'),
    ('WW-GEN', 'WW', 'general', NULL, 'Вывод Общее');

CREATE TABLE as15_steps (
    step   int  PRIMARY KEY,
    title  text NOT NULL
);
INSERT INTO as15_steps (step, title) VALUES
    (1, 'Приветствие'),
    (2, 'Уточнение'),
    (3, 'Работа по обращению'),
    (4, 'Холд'),
    (5, 'Решение'),
    (6, 'Доп. вопрос'),
    (7, 'Завершение');

-- A stage: the action on entering (AS_engine.ACTIONS) and the waiting for its result:
--   expect     - how a reply of the player is read (topic / done / any / yes / more); NULL: replies are only stored;
--   timeout_s  - no reply this long -> the result «timeout»;
--   wait_s     - a timer: this long after entering -> the result «timer»;
--   case_type  - the type the stage belongs to; NULL - a common stage of every type.
CREATE TABLE as15_stages (
    code       text    PRIMARY KEY,
    step       int     NOT NULL REFERENCES as15_steps (step),
    case_type  text    REFERENCES as15_case_types (code),
    title      text    NOT NULL,
    action     text    NOT NULL,
    params     jsonb   NOT NULL DEFAULT '{}',
    expect     text    CHECK (expect IN ('topic', 'done', 'any', 'yes', 'more')),
    timeout_s  float8,
    wait_s     float8
);
INSERT INTO as15_stages (code, step, case_type, title, action, params, expect, timeout_s, wait_s) VALUES
    ('GREET', 1, NULL, 'приветствие: ждём, пока игрок допишет, ищем триггеры', 'wait', '{}', 'topic', NULL, NULL),
    ('RETURN', 1, NULL, 'возврат: ждём, пока игрок допишет (прошлое обращение закрыто тишиной < 24 ч)', 'wait', '{}', 'any', NULL, NULL),
    ('ASK-DOPWW', 2, NULL, 'уточнение: «депозит или вывод?»', 'ask', '{"text": "Подскажите, речь о депозите или о выводе?"}', 'topic', 7200, NULL),
    ('ASK-TOPIC', 2, NULL, 'уточнение: «Какой у вас вопрос?»', 'ask', '{"text": "Какой у вас вопрос?"}', 'topic', 7200, NULL),
    ('BS-MEL', 2, NULL, 'бот: известен ли MelID игрока', 'bs_mel', '{}', NULL, NULL, NULL),
    ('BS-MEL-ASK', 2, NULL, 'бот: запрос ID (MelID)', 'ask', '{"text": "Пришлите ваш ID — номер игрового счёта"}', 'any', 7200, NULL),
    ('BS-MEL-CONFIRM', 2, NULL, 'бот: «Ваш ID — …?»', 'ask', '{"text": "Ваш ID — {mel}?"}', 'yes', 7200, NULL),
    ('BS-MEL-OK', 2, NULL, 'бот: ID подтверждён', 'bs_mel_ok', '{}', NULL, NULL, NULL),
    ('BS-MEL-SAVE', 2, NULL, 'бот: ID из ответа игрока — в players', 'bs_mel_save', '{}', NULL, NULL, NULL),
    ('DOP-ASK-NUMBER', 2, 'DOP-GEN', 'уточнение: запрос номера заявки из бота', 'ask', '{"text": "Перешлите, пожалуйста, сообщение с номером заявки из бота @mbkassa_rucash_bot («Заявка #…»)"}', 'any', 7200, NULL),
    ('DOP-ASK-RECEIPT', 2, 'DOP-GEN', 'уточнение: запрос чека PDF', 'ask', '{"text": "Пришлите чек об оплате в формате PDF"}', 'any', 7200, NULL),
    ('SORT', 2, NULL, 'сортировка по всем сообщениям обращения', 'classify', '{}', NULL, NULL, NULL),
    ('WW-ASK-CODE', 2, 'WW-GEN', 'уточнение: запрос кода вывода', 'ask', '{"text": "Пришлите ваш четырехзначный код вывода"}', 'any', 7200, NULL),
    ('BS-DOP-CAND', 3, NULL, 'бот: последняя заявка игрока', 'bs_dop_candidate', '{"hours": 24}', NULL, NULL, NULL),
    ('BS-DOP-CONFIRM', 3, NULL, 'бот: «Обращаетесь по заявке …?»', 'ask', '{"text": "Обращаетесь по заявке {order}?"}', 'yes', 7200, NULL),
    ('BS-DOP-TAKE', 3, NULL, 'бот: заявка подтверждена игроком', 'bs_take', '{}', NULL, NULL, NULL),
    ('BS-WW-CAND', 3, NULL, 'бот: последний вывод игрока', 'bs_ww_candidate', '{"days": 7}', NULL, NULL, NULL),
    ('BS-WW-CONFIRM', 3, NULL, 'бот: «Обращаетесь по выводу …?»', 'ask', '{"text": "Обращаетесь по выводу {order}?"}', 'yes', 7200, NULL),
    ('BS-WW-TAKE', 3, NULL, 'бот: вывод подтверждён игроком', 'bs_take', '{}', NULL, NULL, NULL),
    ('DOP-FIND', 3, 'DOP-GEN', 'поиск заявки', 'find_deposit', '{}', NULL, NULL, NULL),
    ('DOP-FIND-NUMBER', 3, 'DOP-GEN', 'поиск заявки по номеру', 'find_deposit', '{}', NULL, NULL, NULL),
    ('DOP-FIND-RECEIPT', 3, 'DOP-GEN', 'поиск заявки по чеку', 'find_deposit', '{}', NULL, NULL, NULL),
    ('DOP-STATUS', 3, 'DOP-GEN', 'проверка статуса заявки и времени от чека', 'deposit_status', '{"watch": true, "minutes": 30}', NULL, NULL, NULL),
    ('HANDOVER', 3, NULL, 'передано оператору', 'handover', '{}', NULL, NULL, NULL),
    ('RETURN-WORK', 3, NULL, 'возврат в работу по прошлой заявке', 'restore', '{}', NULL, NULL, NULL),
    ('WW-FIND', 3, 'WW-GEN', 'поиск вывода по коду', 'find_withdrawal', '{}', NULL, NULL, NULL),
    ('WW-FIND-CODE', 3, 'WW-GEN', 'поиск вывода по присланному коду', 'find_withdrawal', '{}', NULL, NULL, NULL),
    ('WW-STATUS', 3, 'WW-GEN', 'проверка вывода: ✅, время от ✅, оплата', 'withdrawal_status', '{"hours": 48, "watch": true}', NULL, NULL, NULL),
    ('DOP>30-HOLD', 4, 'DOP>30', 'холд (РО): ждём ✅, игроку — фразы пула РО, кассе — пуши', 'hold', '{"pool": "RO", "gaps_min": [15, 30, 60], "hung_after": 3, "kassa_stage": "DOP>30-START"}', 'any', NULL, NULL),
    ('DOP>30-START', 4, 'DOP>30', 'холд: заявка на ускорение — игроку и кассе', 'escalate', '{"text": "Направляю вашу заявку на ускорение, ожидайте зачисления", "kassa": ["Проверьте заявку {deposit}\n{mel}", "Нужно что-то запросить у игрока?\n{mel}", "Игрок повторно обращается по заявке {deposit}, проверьте"]}', NULL, NULL, NULL),
    ('WW>48-HOLD', 4, 'WW>48', 'холд (РО): ждём выплату, игроку — фразы пула РО, кассе — пуши', 'hold', '{"pool": "RO", "gaps_min": [60], "hung_after": 3, "kassa_stage": "WW>48-START"}', 'any', NULL, NULL),
    ('WW>48-START', 4, 'WW>48', 'холд: вывод на ускорение — игроку и кассе', 'escalate', '{"text": "Информацию в кассу уже передали, с нашей стороны делаем всё, чтобы ускорить выплату. Ожидайте, вернусь с ответом", "kassa": ["Проверьте заявку {code}\n{mel}", "Были ли выплаты по заявке {code}?\n{mel}", "Игрок повторно обращается по заявке {code}, проверьте"]}', NULL, NULL, NULL),
    ('BS-DOP-CANCELLED', 5, NULL, 'решение: заявка отменена', 'send', '{"text": "Заявка {deposit} отменена. Чтобы пополнить счёт, создайте новую заявку в боте @mbkassa_rucash_bot"}', NULL, NULL, NULL),
    ('BS-DOP-CREDITED', 5, NULL, 'решение: депозит уже зачислен', 'send', '{"text": "Депозит по заявке {deposit} зачислен. Проверьте баланс"}', NULL, NULL, NULL),
    ('BS-WW-PAID', 5, NULL, 'решение: вывод уже выплачен', 'send', '{"text": "Вывод {code} выплачен. Проверьте поступление на карту"}', NULL, NULL, NULL),
    ('DOP<30-FACT', 5, 'DOP<30', 'решение: фактаж о сроках зачисления', 'send', '{"text": "Ваша операция на данный момент обрабатывается, скоро будет выполнена. Стандартное время обработки от 1 до 30 минут"}', 'done', NULL, 300),
    ('DOP>30-DONE', 5, 'DOP>30', 'решение: депозит зачислен (в рабочее время аккаунта)', 'send_open', '{"text": "Ваш депозит успешно зачислен, спасибо за ожидание"}', NULL, NULL, NULL),
    ('HOW2DOP-INSTR', 5, 'HOW2DOP', 'решение: инструкция к пополнению (без поиска заявки)', 'send', '{"text": "Вот как можно пополнить счет через бота:\nСейчас зайдите в бота @mbkassa_rucash_bot.\nЗатем нажмите кнопку ПОПОЛНЕНИЕ.\nВыберите удобный способ пополнения.\nВведите сумму пополнения в рублях.\nОжидайте реквизиты для оплаты.\nОплатите по реквизитам нужную сумму.\nОтправьте чек в PDF или скриншотом"}', NULL, NULL, NULL),
    ('HOW2WW-INSTR', 5, 'HOW2WW', 'решение: инструкция к выводу (без поиска заявки)', 'send', '{"text": "Для создания заявки на вывод:\n1. На сайте перейдите в раздел «Выводы» и выберите метод CБП TG.\n2. Укажите город (в большинстве случаев — Москва) и выберите ту же кассу, через которую ранее производилось пополнение.\n3. Введите сумму и подтвердите операцию с помощью кода подтверждения из SMS.\n4. После создания заявки в личном кабинете (в разделе Запросы на вывод) она будет на модерации. Примерно через 15 минут станет доступна кнопка «Получить код».\n5. Нажмите на неё и скопируйте код вывода.\n6. В боте @mbkassa_rucash_bot нажмите кнопку «Вывести», выберите ту же кассу, что и на сайте (вы ее можете увидеть в сообщение с кодом на сайте), и введите 4-х буквенный код вывода"}', NULL, NULL, NULL),
    ('WW<48-FACT', 5, 'WW<48', 'решение: фактаж о сроке вывода', 'send', '{"text": "Ваша заявка на вывод находится в обработке. Время ожидания зачисления - до 48 часов"}', 'done', NULL, 300),
    ('WW>48-DONE', 5, 'WW>48', 'решение: вывод выплачен (в рабочее время аккаунта)', 'send_open', '{"text": "Успешно зачислено вам на карту, проверьте"}', NULL, NULL, NULL),
    ('HELP', 6, NULL, 'нужна помощь оператора: «Сейчас помогу разобраться»', 'send', '{"text": "Сейчас помогу разобраться"}', NULL, NULL, NULL),
    ('MORE', 6, NULL, 'доп. вопрос', 'ask', '{"text": "Могу ещё чем-нибудь помочь?"}', 'more', 7200, NULL),
    ('RETURN-ASK', 6, NULL, 'уточнение финализации: по прошлой заявке?', 'ask', '{"text": "Подскажите, обращаетесь по заявке {order}?"}', 'yes', 7200, NULL),
    ('BYE', 7, NULL, 'прощание', 'farewell', '{"texts": ["Всегда рад помочь", "Если будут вопросы — обращайтесь, всегда рад помочь", "Обращайтесь при необходимости, на связи"]}', NULL, NULL, NULL);

-- (stage, result) -> the next stage; or the close of the appeal (done / ignored / new_question - closed as done, the
-- reply opens a new appeal). It may set the category and the case type. result '*' - any other result.
-- origin: '*' - every appeal, 'pool' / 'bot' - the appeals of that origin only (taken first).
CREATE TABLE as15_transitions (
    stage          text NOT NULL REFERENCES as15_stages (code),
    result         text NOT NULL,
    origin         text NOT NULL DEFAULT '*' CHECK (origin IN ('*', 'pool', 'bot')),
    next_stage     text REFERENCES as15_stages (code),
    close          text CHECK (close IN ('done', 'ignored', 'new_question')),
    set_category   text REFERENCES as15_categories (code),
    set_case_type  text REFERENCES as15_case_types (code),
    PRIMARY KEY (stage, result, origin),
    CHECK ((next_stage IS NULL) <> (close IS NULL))
);
INSERT INTO as15_transitions (stage, result, origin, next_stage, close, set_category, set_case_type) VALUES
    ('ASK-DOPWW', '*', '*', 'HANDOVER', NULL, NULL, NULL),
    ('ASK-DOPWW', 'DOP', '*', 'DOP-FIND', NULL, 'DOP', 'DOP-GEN'),
    ('ASK-DOPWW', 'DOP', 'bot', 'BS-MEL', NULL, 'DOP', 'DOP-GEN'),
    ('ASK-DOPWW', 'WW', '*', 'WW-FIND', NULL, 'WW', 'WW-GEN'),
    ('ASK-DOPWW', 'WW', 'bot', 'BS-MEL', NULL, 'WW', 'WW-GEN'),
    ('ASK-DOPWW', 'timeout', '*', NULL, 'ignored', NULL, NULL),
    ('ASK-TOPIC', 'BLOCK', '*', 'HANDOVER', NULL, 'BLOCK', 'BLOCK-GEN'),
    ('ASK-TOPIC', 'DOP', '*', 'DOP-FIND', NULL, 'DOP', 'DOP-GEN'),
    ('ASK-TOPIC', 'DOP', 'bot', 'BS-MEL', NULL, 'DOP', 'DOP-GEN'),
    ('ASK-TOPIC', 'HOW2DOP', '*', 'HOW2DOP-INSTR', NULL, 'DOP', 'HOW2DOP'),
    ('ASK-TOPIC', 'HOW2WW', '*', 'HOW2WW-INSTR', NULL, 'WW', 'HOW2WW'),
    ('ASK-TOPIC', 'MONEY', '*', 'ASK-DOPWW', NULL, NULL, NULL),
    ('ASK-TOPIC', 'PROMO', '*', 'HANDOVER', NULL, 'PROMO', 'PROMO-GEN'),
    ('ASK-TOPIC', 'WW', '*', 'WW-FIND', NULL, 'WW', 'WW-GEN'),
    ('ASK-TOPIC', 'WW', 'bot', 'BS-MEL', NULL, 'WW', 'WW-GEN'),
    ('ASK-TOPIC', 'mixed', '*', 'HANDOVER', NULL, NULL, NULL),
    ('ASK-TOPIC', 'none', '*', 'HANDOVER', NULL, NULL, NULL),
    ('ASK-TOPIC', 'timeout', '*', NULL, 'ignored', NULL, NULL),
    ('BS-DOP-CANCELLED', 'sent', 'bot', 'MORE', NULL, NULL, NULL),
    ('BS-DOP-CAND', 'found', 'bot', 'BS-DOP-CONFIRM', NULL, NULL, NULL),
    ('BS-DOP-CAND', 'none', 'bot', 'DOP-ASK-RECEIPT', NULL, NULL, NULL),
    ('BS-DOP-CONFIRM', 'reply', 'bot', 'DOP-ASK-RECEIPT', NULL, NULL, NULL),
    ('BS-DOP-CONFIRM', 'timeout', 'bot', NULL, 'ignored', NULL, NULL),
    ('BS-DOP-CONFIRM', 'yes', 'bot', 'BS-DOP-TAKE', NULL, NULL, NULL),
    ('BS-DOP-CREDITED', 'sent', '*', 'MORE', NULL, NULL, NULL),
    ('BS-DOP-CREDITED', 'sent', 'bot', 'MORE', NULL, NULL, NULL),
    ('BS-DOP-TAKE', '*', 'bot', 'DOP-ASK-RECEIPT', NULL, NULL, NULL),
    ('BS-DOP-TAKE', 'found', 'bot', 'DOP-STATUS', NULL, NULL, NULL),
    ('BS-MEL', 'known', 'bot', 'BS-MEL-CONFIRM', NULL, NULL, NULL),
    ('BS-MEL', 'unknown', 'bot', 'BS-MEL-ASK', NULL, NULL, NULL),
    ('BS-MEL-ASK', 'reply', 'bot', 'BS-MEL-SAVE', NULL, NULL, NULL),
    ('BS-MEL-ASK', 'timeout', 'bot', NULL, 'ignored', NULL, NULL),
    ('BS-MEL-CONFIRM', 'reply', 'bot', 'BS-MEL-ASK', NULL, NULL, NULL),
    ('BS-MEL-CONFIRM', 'timeout', 'bot', NULL, 'ignored', NULL, NULL),
    ('BS-MEL-CONFIRM', 'yes', 'bot', 'BS-MEL-OK', NULL, NULL, NULL),
    ('BS-MEL-OK', '*', 'bot', 'HANDOVER', NULL, NULL, NULL),
    ('BS-MEL-OK', 'DOP', 'bot', 'BS-DOP-CAND', NULL, NULL, NULL),
    ('BS-MEL-OK', 'WW', 'bot', 'BS-WW-CAND', NULL, NULL, NULL),
    ('BS-MEL-SAVE', '*', 'bot', 'HANDOVER', NULL, NULL, NULL),
    ('BS-MEL-SAVE', 'DOP', 'bot', 'BS-DOP-CAND', NULL, NULL, NULL),
    ('BS-MEL-SAVE', 'WW', 'bot', 'BS-WW-CAND', NULL, NULL, NULL),
    ('BS-MEL-SAVE', 'bad', 'bot', 'BS-MEL-ASK', NULL, NULL, NULL),
    ('BS-WW-CAND', 'found', '*', 'BS-WW-CONFIRM', NULL, NULL, NULL),
    ('BS-WW-CAND', 'found', 'bot', 'BS-WW-CONFIRM', NULL, NULL, NULL),
    ('BS-WW-CAND', 'none', '*', 'WW-ASK-CODE', NULL, NULL, NULL),
    ('BS-WW-CAND', 'none', 'bot', 'WW-ASK-CODE', NULL, NULL, NULL),
    ('BS-WW-CONFIRM', 'reply', '*', 'WW-ASK-CODE', NULL, NULL, NULL),
    ('BS-WW-CONFIRM', 'reply', 'bot', 'WW-ASK-CODE', NULL, NULL, NULL),
    ('BS-WW-CONFIRM', 'timeout', '*', NULL, 'ignored', NULL, NULL),
    ('BS-WW-CONFIRM', 'timeout', 'bot', NULL, 'ignored', NULL, NULL),
    ('BS-WW-CONFIRM', 'yes', '*', 'BS-WW-TAKE', NULL, NULL, NULL),
    ('BS-WW-CONFIRM', 'yes', 'bot', 'BS-WW-TAKE', NULL, NULL, NULL),
    ('BS-WW-PAID', 'sent', 'bot', 'MORE', NULL, NULL, NULL),
    ('BS-WW-TAKE', '*', '*', 'WW-ASK-CODE', NULL, NULL, NULL),
    ('BS-WW-TAKE', '*', 'bot', 'WW-ASK-CODE', NULL, NULL, NULL),
    ('BS-WW-TAKE', 'found', '*', 'WW-STATUS', NULL, NULL, NULL),
    ('BS-WW-TAKE', 'found', 'bot', 'WW-STATUS', NULL, NULL, NULL),
    ('BYE', 'sent', '*', NULL, 'done', NULL, NULL),
    ('DOP-ASK-NUMBER', 'reply', '*', 'DOP-FIND-NUMBER', NULL, NULL, NULL),
    ('DOP-ASK-NUMBER', 'timeout', '*', NULL, 'ignored', NULL, NULL),
    ('DOP-ASK-RECEIPT', 'reply', '*', 'DOP-FIND-RECEIPT', NULL, NULL, NULL),
    ('DOP-ASK-RECEIPT', 'timeout', '*', NULL, 'ignored', NULL, NULL),
    ('DOP-FIND', 'found', '*', 'DOP-STATUS', NULL, NULL, NULL),
    ('DOP-FIND', 'no_receipt', '*', 'DOP-ASK-RECEIPT', NULL, NULL, NULL),
    ('DOP-FIND', 'not_found', '*', 'DOP-ASK-NUMBER', NULL, NULL, NULL),
    ('DOP-FIND-NUMBER', '*', '*', 'HANDOVER', NULL, NULL, NULL),
    ('DOP-FIND-NUMBER', 'found', '*', 'DOP-STATUS', NULL, NULL, NULL),
    ('DOP-FIND-RECEIPT', '*', '*', 'DOP-ASK-NUMBER', NULL, NULL, NULL),
    ('DOP-FIND-RECEIPT', 'found', '*', 'DOP-STATUS', NULL, NULL, NULL),
    ('DOP-STATUS', '*', '*', 'HANDOVER', NULL, NULL, NULL),
    ('DOP-STATUS', 'cancelled', 'bot', 'BS-DOP-CANCELLED', NULL, NULL, NULL),
    ('DOP-STATUS', 'gt30', '*', 'DOP>30-START', NULL, NULL, 'DOP>30'),
    ('DOP-STATUS', 'lt30', '*', 'DOP<30-FACT', NULL, NULL, 'DOP<30'),
    ('DOP-STATUS', 'success', '*', 'BS-DOP-CREDITED', NULL, NULL, NULL),
    ('DOP-STATUS', 'success', 'bot', 'BS-DOP-CREDITED', NULL, NULL, NULL),
    ('DOP<30-FACT', 'done', '*', 'BYE', NULL, NULL, NULL),
    ('DOP<30-FACT', 'recheck_dop', '*', 'DOP-STATUS', NULL, NULL, NULL),
    ('DOP<30-FACT', 'reply', '*', 'MORE', NULL, NULL, NULL),
    ('DOP<30-FACT', 'timer', '*', 'MORE', NULL, NULL, NULL),
    ('DOP>30-DONE', 'sent', '*', 'MORE', NULL, NULL, NULL),
    ('DOP>30-DONE', 'timer', '*', 'DOP>30-DONE', NULL, NULL, NULL),
    ('DOP>30-HOLD', 'cancelled', '*', 'HANDOVER', NULL, NULL, NULL),
    ('DOP>30-HOLD', 'rejected', '*', 'HANDOVER', NULL, NULL, NULL),
    ('DOP>30-HOLD', 'success', '*', 'DOP>30-DONE', NULL, NULL, NULL),
    ('DOP>30-START', 'sent', '*', 'DOP>30-HOLD', NULL, NULL, NULL),
    ('GREET', 'BLOCK', '*', 'HANDOVER', NULL, 'BLOCK', 'BLOCK-GEN'),
    ('GREET', 'DOP', '*', 'DOP-FIND', NULL, 'DOP', 'DOP-GEN'),
    ('GREET', 'DOP', 'bot', 'BS-MEL', NULL, 'DOP', 'DOP-GEN'),
    ('GREET', 'HOW2DOP', '*', 'HOW2DOP-INSTR', NULL, 'DOP', 'HOW2DOP'),
    ('GREET', 'HOW2WW', '*', 'HOW2WW-INSTR', NULL, 'WW', 'HOW2WW'),
    ('GREET', 'MONEY', '*', 'ASK-DOPWW', NULL, NULL, NULL),
    ('GREET', 'PROMO', '*', 'HANDOVER', NULL, 'PROMO', 'PROMO-GEN'),
    ('GREET', 'WW', '*', 'WW-FIND', NULL, 'WW', 'WW-GEN'),
    ('GREET', 'WW', 'bot', 'BS-MEL', NULL, 'WW', 'WW-GEN'),
    ('GREET', 'mixed', '*', 'HANDOVER', NULL, NULL, NULL),
    ('GREET', 'none', '*', 'ASK-TOPIC', NULL, NULL, NULL),
    ('GREET', 'thanks', '*', NULL, 'done', NULL, NULL),
    ('HELP', 'sent', '*', 'HANDOVER', NULL, NULL, NULL),
    ('HOW2DOP-INSTR', 'sent', '*', 'MORE', NULL, NULL, NULL),
    ('HOW2WW-INSTR', 'sent', '*', 'MORE', NULL, NULL, NULL),
    ('MORE', 'done', '*', 'BYE', NULL, NULL, NULL),
    ('MORE', 'recheck_dop', '*', 'DOP-STATUS', NULL, NULL, NULL),
    ('MORE', 'recheck_ww', '*', 'WW-STATUS', NULL, NULL, NULL),
    ('MORE', 'reply', '*', NULL, 'new_question', NULL, NULL),
    ('MORE', 'timeout', '*', NULL, 'done', NULL, NULL),
    ('MORE', 'trouble', '*', 'HELP', NULL, NULL, NULL),
    ('MORE', 'yes', '*', 'HELP', NULL, NULL, NULL),
    ('RETURN', 'reply', '*', 'RETURN-ASK', NULL, NULL, NULL),
    ('RETURN-ASK', 'reply', '*', 'SORT', NULL, NULL, NULL),
    ('RETURN-ASK', 'timeout', '*', NULL, 'ignored', NULL, NULL),
    ('RETURN-ASK', 'yes', '*', 'RETURN-WORK', NULL, NULL, NULL),
    ('RETURN-WORK', 'DOP', '*', 'DOP-STATUS', NULL, NULL, NULL),
    ('SORT', 'BLOCK', '*', 'HANDOVER', NULL, 'BLOCK', 'BLOCK-GEN'),
    ('SORT', 'DOP', '*', 'DOP-FIND', NULL, 'DOP', 'DOP-GEN'),
    ('SORT', 'DOP', 'bot', 'BS-MEL', NULL, 'DOP', 'DOP-GEN'),
    ('SORT', 'HOW2DOP', '*', 'HOW2DOP-INSTR', NULL, 'DOP', 'HOW2DOP'),
    ('SORT', 'HOW2WW', '*', 'HOW2WW-INSTR', NULL, 'WW', 'HOW2WW'),
    ('SORT', 'MONEY', '*', 'ASK-DOPWW', NULL, NULL, NULL),
    ('SORT', 'PROMO', '*', 'HANDOVER', NULL, 'PROMO', 'PROMO-GEN'),
    ('SORT', 'WW', '*', 'WW-FIND', NULL, 'WW', 'WW-GEN'),
    ('SORT', 'WW', 'bot', 'BS-MEL', NULL, 'WW', 'WW-GEN'),
    ('SORT', 'mixed', '*', 'HANDOVER', NULL, NULL, NULL),
    ('SORT', 'none', '*', 'ASK-TOPIC', NULL, NULL, NULL),
    ('SORT', 'thanks', '*', NULL, 'done', NULL, NULL),
    ('WW-ASK-CODE', 'reply', '*', 'WW-FIND-CODE', NULL, NULL, NULL),
    ('WW-ASK-CODE', 'timeout', '*', NULL, 'ignored', NULL, NULL),
    ('WW-FIND', 'found', '*', 'WW-STATUS', NULL, NULL, NULL),
    ('WW-FIND', 'no_code', '*', 'BS-WW-CAND', NULL, NULL, NULL),
    ('WW-FIND', 'not_found', '*', 'HANDOVER', NULL, NULL, NULL),
    ('WW-FIND-CODE', '*', '*', 'HANDOVER', NULL, NULL, NULL),
    ('WW-FIND-CODE', 'found', '*', 'WW-STATUS', NULL, NULL, NULL),
    ('WW-STATUS', '*', '*', 'HANDOVER', NULL, NULL, NULL),
    ('WW-STATUS', 'gt48', '*', 'WW>48-START', NULL, NULL, 'WW>48'),
    ('WW-STATUS', 'lt48', '*', 'WW<48-FACT', NULL, NULL, 'WW<48'),
    ('WW-STATUS', 'open', '*', 'WW<48-FACT', NULL, NULL, 'WW<48'),
    ('WW-STATUS', 'open', 'bot', 'WW<48-FACT', NULL, NULL, 'WW<48'),
    ('WW-STATUS', 'paid', 'bot', 'BS-WW-PAID', NULL, NULL, NULL),
    ('WW<48-FACT', 'done', '*', 'BYE', NULL, NULL, NULL),
    ('WW<48-FACT', 'recheck_ww', '*', 'WW-STATUS', NULL, NULL, NULL),
    ('WW<48-FACT', 'reply', '*', 'MORE', NULL, NULL, NULL),
    ('WW<48-FACT', 'timer', '*', 'MORE', NULL, NULL, NULL),
    ('WW>48-DONE', 'sent', '*', 'MORE', NULL, NULL, NULL),
    ('WW>48-DONE', 'timer', '*', 'WW>48-DONE', NULL, NULL, NULL),
    ('WW>48-HOLD', 'cancelled', '*', 'HANDOVER', NULL, NULL, NULL),
    ('WW>48-HOLD', 'rejected', '*', 'HANDOVER', NULL, NULL, NULL),
    ('WW>48-HOLD', 'success', '*', 'WW>48-DONE', NULL, NULL, NULL),
    ('WW>48-START', 'sent', '*', 'WW>48-HOLD', NULL, NULL, NULL);

-- The triggers of a category (or of an exact case type) in the messages of the player: a regular expression on the text
-- in lower case (Python `re`), or a media type; `unless` - the same text with this does not count.
CREATE TABLE as15_triggers (
    id         serial PRIMARY KEY,
    category   text   NOT NULL REFERENCES as15_categories (code),
    case_type  text   REFERENCES as15_case_types (code),
    name       text   NOT NULL UNIQUE,
    pattern    text,
    media      text,
    unless     text,
    CHECK ((pattern IS NULL) <> (media IS NULL))
);
INSERT INTO as15_triggers (id, category, case_type, name, pattern, media, unless) VALUES
    (1, 'DOP', NULL, 'dop.popoln', 'п[оа]п[оа]лн', NULL, NULL),
    (2, 'DOP', NULL, 'dop.deposit', 'д[еи]п[оа]з', NULL, 'вносили\s+депозит'),
    (3, 'DOP', NULL, 'dop.dep', '(?<![а-яёa-z0-9])(?:за)?д[еэ]п(?:а|у|ом|е|ы|ов|нул|нула|нули|нуть|ну|ал|ала|али|ать)?(?![а-яёa-z0-9])', NULL, NULL),
    (4, 'DOP', NULL, 'dop.zakinul', 'зак[иі]н|закид', NULL, 'код'),
    (5, 'DOP', NULL, 'dop.na_igru', 'на\s+игр(?:у|овой)', NULL, NULL),
    (6, 'DOP', NULL, 'dop.receipt', '(?<![а-яёa-z0-9])ч[еэ]к(?:а|у|ом|и|ов|е)?(?![а-яёa-z0-9])|квитанц', NULL, NULL),
    (7, 'DOP', NULL, 'dop.paid', 'оплатил|оплачен', NULL, NULL),
    (8, 'DOP', NULL, 'dop.sent', 'перевел', NULL, NULL),
    (9, 'DOP', NULL, 'dop.payment', 'платеж', NULL, NULL),
    (10, 'DOP', NULL, 'dop.pdf', NULL, 'pdf', NULL),
    (11, 'DOP', NULL, 'dop.bot', 'переведите\s+точную\s+сумму|заявка\s*#?\s*[\d  ]+\s*создана|epos\s*id|реквизиты\s+для\s+оплаты|метод\s+пополнения|ожидание\s+реквизитов', NULL, NULL),
    (12, 'WW', NULL, 'ww.vyvod', 'вывод|вывел|вывест|вывед', NULL, NULL),
    (13, 'WW', NULL, 'ww.vyplata', 'выплат', NULL, NULL),
    (14, 'WW', NULL, 'ww.vyigrysh', 'выигр[ыи]ш', NULL, NULL),
    (15, 'PROMO', NULL, 'promo.promo', 'промо|бонус|фриспин|(?<![а-яёa-z0-9])акци', NULL, NULL),
    (16, 'BLOCK', NULL, 'block.block', 'блок|(?<![а-яёa-z0-9])бан(?:а|е|у|ом)?(?![а-яёa-z0-9])', NULL, NULL),
    (17, 'DOP', 'HOW2DOP', 'case.how2dop', '(как|где|куда|через что|каким образом|можно|могу|могли бы|получится|возможно|хочу|хотел[аи]?|подскаж\w*|расскаж\w*|объясни\w*|научи\w*)[^.?!\n]{0,35}(п[оа]п[оа]лн|деп[ао]з|депн|депат|закин|внести|положить|оплатить|оплачивать)|(п[оа]п[оа]лн\w*|депозит\w*)[^.?!\n]{0,20}(как|можно)(?![а-яё])|инструкц\w*[^.?!\n]{0,20}(деп|попол)', NULL, '(?<![а-яё])не\s*(пришл|приш[её]л|зачисл|мог|получ|выход|работ|вид)|немог|долго|ждать|жду|ожида|статус|ускор|завис|отмен|отклон|когда|сколько|вывод|вывест|вывел|выплат|через как\w* касс|какую касс|заявк|#\s?\d|верн|блок|пропал|где мо[йиё]|не туда|ошиб|чек|максим|лимит|(?<![а-яё])дела(?![а-яё])|не\s*да[её]т|бонус|промо'),
    (18, 'WW', 'HOW2WW', 'case.how2ww', '(как|каким образом|хочу|хотел\w*|можно|могу|подскаж\w*|расскаж\w*|объясни\w*|научи\w*)[^.?!\n]{0,25}(вывест|выводить|снять деньги|снять выигр)|(как|где)[^.?!\n]{0,20}(получить|взять|найти)\s+код\w*\s+вывод|раздел\w*\s+\W?запрос\w* на вывод|инструкц\w*[^.?!\n]{0,20}вывод|как\s+(сделать|оформить|создать)\s+(заявку\s+на\s+)?вывод', NULL, '(?<![а-яё])не\s*(пришл|приш[её]л|поступ|зачисл|мог|получ|выход|работ|вид)|долго|ждать|жду|ожида|статус|ускор|завис|отмен|когда|сколько|что\s+с\s|где\s+мо|этап|стади|узнать|по поводу|какую касс|через что|блок|верн|деп|попол|частями|кассир|крипт'),
    (19, 'MONEY', NULL, 'money.not_came', '(средств|деньг|деньж|денег|бабк|оплат\w* не)[^.?!\n]{0,30}(?<![а-яё])не\s*(пришл|приш[её]л|поступ|зачисл|дошл|дош[её]л|вернул)|(?<![а-яё])не\s*(пришл|приш[её]л|поступ|зачисл|дошл)\w*[^.?!\n]{0,30}(средств|деньг|денег)|где\s+(мои\s+|же\s+)?(деньг|денег|средств)|результат\w*\s+ноль', NULL, NULL);
SELECT setval(pg_get_serial_sequence('as15_triggers', 'id'), (SELECT max(id) FROM as15_triggers));

-- The answers of the player that end the question (expect = done), compared without case and punctuation.
CREATE TABLE as15_answers (
    kind  text NOT NULL,
    text  text NOT NULL,
    PRIMARY KEY (kind, text)
);
INSERT INTO as15_answers (kind, text) VALUES
    ('done', '+'),
    ('done', 'ok'),
    ('done', 'благодарю'),
    ('done', 'благодарю вас'),
    ('done', 'больше нет'),
    ('done', 'буду ждать'),
    ('done', 'вопросов нет'),
    ('done', 'все'),
    ('done', 'все пришло'),
    ('done', 'жду'),
    ('done', 'ладно'),
    ('done', 'неа'),
    ('done', 'нет'),
    ('done', 'нет вопросов'),
    ('done', 'нет спасибо'),
    ('done', 'ожидаю'),
    ('done', 'ок'),
    ('done', 'окей'),
    ('done', 'отлично'),
    ('done', 'получил'),
    ('done', 'получила'),
    ('done', 'понял'),
    ('done', 'поняла'),
    ('done', 'понятно'),
    ('done', 'пришло'),
    ('done', 'спасибо'),
    ('done', 'спасибо большое'),
    ('done', 'спасибо вам'),
    ('done', 'спс'),
    ('done', 'супер'),
    ('done', 'хорошо'),
    ('done', 'ясно'),
    ('done', '👍');

-- The dictionary (AS_dictionary.md): a word or a phrase of a player -> YES / NO, or a category it names.
CREATE TABLE as15_words (
    word  text PRIMARY KEY,
    norm  text NOT NULL,
    note  text
);
INSERT INTO as15_words (word, norm, note) VALUES
    ('деп', 'DOP', 'алиас депозита'),
    ('депозит', 'DOP', 'алиас депозита'),
    ('доп', 'DOP', 'алиас депозита'),
    ('закинул', 'DOP', 'алиас депозита'),
    ('закинула', 'DOP', 'алиас депозита'),
    ('зачисление', 'DOP', 'алиас депозита'),
    ('не зачислили', 'DOP', 'алиас депозита'),
    ('не пришли деньги на баланс', 'DOP', 'алиас депозита'),
    ('оплатил', 'DOP', 'алиас депозита'),
    ('оплатила', 'DOP', 'алиас депозита'),
    ('пополнение', 'DOP', 'алиас депозита'),
    ('пополнил', 'DOP', 'алиас депозита'),
    ('пополнила', 'DOP', 'алиас депозита'),
    ('пополнить', 'DOP', 'алиас депозита'),
    ('чек', 'DOP', 'алиас депозита'),
    ('no', 'NO', 'отказ'),
    ('другая', 'NO', 'отказ'),
    ('другой вопрос', 'NO', 'отказ'),
    ('не', 'NO', 'отказ'),
    ('не по ней', 'NO', 'отказ'),
    ('не эта', 'NO', 'отказ'),
    ('неа', 'NO', 'отказ'),
    ('нет', 'NO', 'отказ'),
    ('нет другая', 'NO', 'отказ'),
    ('нет не', 'NO', 'отказ'),
    ('нет не по ней', 'NO', 'отказ'),
    ('ноу', 'NO', 'отказ'),
    ('по другой', 'NO', 'отказ'),
    ('все равно не выходит', 'TROUBLE', 'вопрос не решён'),
    ('все равно не получается', 'TROUBLE', 'вопрос не решён'),
    ('не выйдет', 'TROUBLE', 'вопрос не решён'),
    ('не выходит', 'TROUBLE', 'вопрос не решён'),
    ('не вышло', 'TROUBLE', 'вопрос не решён'),
    ('не могу', 'TROUBLE', 'вопрос не решён'),
    ('не получается', 'TROUBLE', 'вопрос не решён'),
    ('не получилось', 'TROUBLE', 'вопрос не решён'),
    ('не помогло', 'TROUBLE', 'вопрос не решён'),
    ('не понимаю', 'TROUBLE', 'вопрос не решён'),
    ('не понял', 'TROUBLE', 'вопрос не решён'),
    ('не поняла', 'TROUBLE', 'вопрос не решён'),
    ('не понятно', 'TROUBLE', 'вопрос не решён'),
    ('не работает', 'TROUBLE', 'вопрос не решён'),
    ('непонятно', 'TROUBLE', 'вопрос не решён'),
    ('нет не выходит', 'TROUBLE', 'вопрос не решён'),
    ('нет не получается', 'TROUBLE', 'вопрос не решён'),
    ('ничего не выходит', 'TROUBLE', 'вопрос не решён'),
    ('ничего не получается', 'TROUBLE', 'вопрос не решён'),
    ('так и не получилось', 'TROUBLE', 'вопрос не решён'),
    ('вывел', 'WW', 'алиас вывода'),
    ('вывела', 'WW', 'алиас вывода'),
    ('вывести', 'WW', 'алиас вывода'),
    ('вывод', 'WW', 'алиас вывода'),
    ('выигрыш', 'WW', 'алиас вывода'),
    ('выплата', 'WW', 'алиас вывода'),
    ('кешаут', 'WW', 'алиас вывода'),
    ('кэшаут', 'WW', 'алиас вывода'),
    ('снятие', 'WW', 'алиас вывода'),
    ('снять', 'WW', 'алиас вывода'),
    ('+', 'YES', 'согласие'),
    ('yep', 'YES', 'согласие'),
    ('yes', 'YES', 'согласие'),
    ('ага', 'YES', 'согласие'),
    ('безусловно', 'YES', 'согласие'),
    ('верно', 'YES', 'согласие'),
    ('дa', 'YES', 'согласие'),
    ('да', 'YES', 'согласие'),
    ('да да', 'YES', 'согласие'),
    ('да да да', 'YES', 'согласие'),
    ('да есть', 'YES', 'есть ещё вопрос'),
    ('да есть вопрос', 'YES', 'есть ещё вопрос'),
    ('да конечно', 'YES', 'согласие'),
    ('да она', 'YES', 'согласие'),
    ('да остались', 'YES', 'есть ещё вопрос'),
    ('да по ней', 'YES', 'согласие'),
    ('да по этой', 'YES', 'согласие'),
    ('да помогите', 'YES', 'есть ещё вопрос'),
    ('да эта', 'YES', 'согласие'),
    ('есть вопрос', 'YES', 'есть ещё вопрос'),
    ('есть еще вопрос', 'YES', 'есть ещё вопрос'),
    ('еще вопрос', 'YES', 'есть ещё вопрос'),
    ('именно', 'YES', 'согласие'),
    ('йес', 'YES', 'согласие'),
    ('конечно', 'YES', 'согласие'),
    ('ну да', 'YES', 'согласие'),
    ('она', 'YES', 'согласие'),
    ('остались вопросы', 'YES', 'есть ещё вопрос'),
    ('по ней', 'YES', 'согласие'),
    ('по этой', 'YES', 'согласие'),
    ('разумеется', 'YES', 'согласие'),
    ('так точно', 'YES', 'согласие'),
    ('точно', 'YES', 'согласие'),
    ('у меня остались вопросы', 'YES', 'есть ещё вопрос'),
    ('угу', 'YES', 'согласие'),
    ('эта', 'YES', 'согласие'),
    ('👍', 'YES', 'согласие');

-- The pools of the phrases of a hold (RO).
CREATE TABLE as15_phrases (
    pool  text NOT NULL,
    text  text NOT NULL,
    PRIMARY KEY (pool, text)
);
INSERT INTO as15_phrases (pool, text) VALUES
    ('RO', 'Ваш вопрос не забыт, делаю все возможное для скорейшего зачисления'),
    ('RO', 'Ваш вопрос уже в работе, делаю все, чтобы ускорить решение'),
    ('RO', 'Ваша заявка в приоритете, ускоряю зачисление'),
    ('RO', 'Вопрос в процессе решения, скоро всё будет готово'),
    ('RO', 'Держу вашу заявку на контроле, скоро вернусь с ответом'),
    ('RO', 'Заявка в работе, сообщу сразу, как только средства поступят'),
    ('RO', 'Заявка на контроле, как только будет результат — сразу сообщу'),
    ('RO', 'Ожидаем ответа кассы, ваша заявка уже на ускорении'),
    ('RO', 'Понимаю ваше ожидание, заявка уже в работе'),
    ('RO', 'Продолжаю работать по вашей заявке, ожидайте, пожалуйста'),
    ('RO', 'Работаем над вашей заявкой, осталось совсем немного'),
    ('RO', 'Слежу за вашей заявкой, ожидайте, пожалуйста, зачисления'),
    ('RO', 'Уже работаю по вашей заявке, ожидайте'),
    ('RO', 'Уже связался с кассой, ожидаем подтверждения');

-- The variants of the text of a stage (D-AS-43); its own text is in `params`.
CREATE TABLE as15_variants (
    stage  text NOT NULL REFERENCES as15_stages (code),
    text   text NOT NULL,
    PRIMARY KEY (stage, text)
);
INSERT INTO as15_variants (stage, text) VALUES
    ('ASK-DOPWW', 'Ваш вопрос касается депозита или вывода?'),
    ('ASK-DOPWW', 'Подскажите, вопрос о депозите или о выводе?'),
    ('ASK-DOPWW', 'Подскажите, вы обращаетесь по депозиту или по выводу?'),
    ('ASK-DOPWW', 'Уточните, пожалуйста, это вопрос о депозите или о выводе?'),
    ('ASK-DOPWW', 'Уточните, пожалуйста: вопрос по депозиту или по выводу?'),
    ('ASK-TOPIC', 'Напишите, пожалуйста, ваш вопрос'),
    ('ASK-TOPIC', 'Опишите, пожалуйста, ваш вопрос'),
    ('ASK-TOPIC', 'Подскажите, какой у вас вопрос?'),
    ('ASK-TOPIC', 'С каким вопросом обращаетесь?'),
    ('ASK-TOPIC', 'Чем могу помочь?'),
    ('BS-DOP-CANCELLED', 'Заявка {deposit} отменена — чтобы пополнить счёт, создайте новую заявку в боте @mbkassa_rucash_bot'),
    ('BS-DOP-CANCELLED', 'Заявка {deposit} отменена. Для пополнения счёта создайте, пожалуйста, новую заявку в боте @mbkassa_rucash_bot'),
    ('BS-DOP-CANCELLED', 'Заявка {deposit} отменена. Если хотите пополнить счёт, создайте новую заявку в боте @mbkassa_rucash_bot'),
    ('BS-DOP-CONFIRM', 'Ваш вопрос касается заявки {order}?'),
    ('BS-DOP-CONFIRM', 'Вы обращаетесь по заявке {order}?'),
    ('BS-DOP-CONFIRM', 'Подскажите, вопрос по заявке {order}?'),
    ('BS-DOP-CONFIRM', 'Правильно понимаю, вы по заявке {order}?'),
    ('BS-DOP-CREDITED', 'Депозит по заявке {deposit} зачислен, проверьте, пожалуйста, баланс'),
    ('BS-DOP-CREDITED', 'Заявка {deposit} выполнена — депозит зачислен. Проверьте баланс'),
    ('BS-DOP-CREDITED', 'По заявке {deposit} депозит уже зачислен. Проверьте, пожалуйста, баланс'),
    ('BS-MEL-ASK', 'Напишите, пожалуйста, ваш ID (номер игрового счёта)'),
    ('BS-MEL-ASK', 'Отправьте ваш ID — номер игрового счёта, пожалуйста'),
    ('BS-MEL-ASK', 'Подскажите, пожалуйста, ваш ID — номер игрового счёта'),
    ('BS-MEL-ASK', 'Пришлите, пожалуйста, ваш ID — номер игрового счёта'),
    ('BS-MEL-CONFIRM', 'Ваш ID {mel}, верно?'),
    ('BS-MEL-CONFIRM', 'Подскажите, ваш ID — {mel}?'),
    ('BS-MEL-CONFIRM', 'Правильно понимаю, ваш ID — {mel}?'),
    ('BS-MEL-CONFIRM', 'Уточните, пожалуйста: ваш ID — {mel}?'),
    ('BS-WW-CONFIRM', 'Ваш вопрос касается вывода {order}?'),
    ('BS-WW-CONFIRM', 'Вы обращаетесь по выводу {order}?'),
    ('BS-WW-CONFIRM', 'Подскажите, вопрос по выводу {order}?'),
    ('BS-WW-CONFIRM', 'Правильно понимаю, вы по выводу {order}?'),
    ('BS-WW-PAID', 'Вывод {code} выплачен, проверьте, пожалуйста, поступление на карту'),
    ('BS-WW-PAID', 'Вывод {code} уже выплачен. Проверьте, пожалуйста, зачисление на карту'),
    ('BS-WW-PAID', 'По выводу {code} выплата выполнена. Проверьте поступление на карту'),
    ('BYE', 'Всегда на связи, обращайтесь'),
    ('BYE', 'Рад был помочь, обращайтесь'),
    ('BYE', 'Хорошего дня, если что — я на связи'),
    ('DOP-ASK-NUMBER', 'Для проверки перешлите сообщение из бота @mbkassa_rucash_bot с номером вашей заявки («Заявка #…»)'),
    ('DOP-ASK-NUMBER', 'Перешлите сюда сообщение «Заявка #…» из бота @mbkassa_rucash_bot, где указан номер заявки'),
    ('DOP-ASK-NUMBER', 'Пожалуйста, перешлите сообщение из бота @mbkassa_rucash_bot с номером заявки («Заявка #…»)'),
    ('DOP-ASK-NUMBER', 'Пришлите, пожалуйста, пересылкой сообщение с номером заявки из бота @mbkassa_rucash_bot («Заявка #…»)'),
    ('DOP-ASK-NUMBER', 'Чтобы проверить депозит, перешлите, пожалуйста, сообщение с номером заявки из бота @mbkassa_rucash_bot («Заявка #…»)'),
    ('DOP-ASK-RECEIPT', 'Для проверки нужен чек об оплате в формате PDF — пришлите его, пожалуйста'),
    ('DOP-ASK-RECEIPT', 'Отправьте, пожалуйста, чек об оплате в формате PDF'),
    ('DOP-ASK-RECEIPT', 'Пожалуйста, пришлите чек об оплате файлом в формате PDF'),
    ('DOP-ASK-RECEIPT', 'Пришлите чек об оплате, пожалуйста, — нужен файл в формате PDF'),
    ('DOP-ASK-RECEIPT', 'Пришлите, пожалуйста, чек об оплате в формате PDF'),
    ('DOP<30-FACT', 'Ваш депозит в обработке и скоро будет зачислен. Стандартное время обработки — от 1 до 30 минут'),
    ('DOP<30-FACT', 'Ваша заявка сейчас обрабатывается и скоро будет выполнена. Стандартный срок обработки — от 1 до 30 минут'),
    ('DOP<30-FACT', 'Ваша операция сейчас в обработке и скоро будет выполнена. Стандартное время обработки — от 1 до 30 минут'),
    ('DOP<30-FACT', 'Заявка уже обрабатывается, скоро будет выполнена. Обычно обработка занимает от 1 до 30 минут'),
    ('DOP<30-FACT', 'Операция обрабатывается, ожидайте, пожалуйста. Стандартное время обработки — от 1 до 30 минут'),
    ('DOP>30-DONE', 'Ваш депозит зачислен, благодарю за ожидание'),
    ('DOP>30-DONE', 'Ваш депозит успешно зачислен. Спасибо, что дождались'),
    ('DOP>30-DONE', 'Готово, депозит зачислен. Спасибо за ожидание'),
    ('DOP>30-DONE', 'Депозит успешно зачислен, спасибо за ожидание'),
    ('DOP>30-START', 'Ваша заявка направлена на ускорение, ожидайте зачисления'),
    ('DOP>30-START', 'Запросил ускорение по вашей заявке, ожидайте зачисления, пожалуйста'),
    ('DOP>30-START', 'Направил вашу заявку в кассу на ускорение, ожидайте зачисления'),
    ('DOP>30-START', 'Отправил заявку на ускорение, ожидайте, пожалуйста, зачисления'),
    ('DOP>30-START', 'Передаю вашу заявку на ускорение, ожидайте зачисления'),
    ('HELP', 'Помогу разобраться, минуту'),
    ('HELP', 'Сейчас подключусь и помогу разобраться'),
    ('HELP', 'Сейчас помогу разобраться с вашим вопросом'),
    ('HELP', 'Сейчас разберусь и помогу'),
    ('MORE', 'Есть ещё вопросы, с которыми помочь?'),
    ('MORE', 'Могу ещё чем-то помочь?'),
    ('MORE', 'Нужна ещё помощь?'),
    ('MORE', 'Остались ещё вопросы?'),
    ('MORE', 'Подскажите, могу ещё чем-нибудь помочь?'),
    ('RETURN-ASK', 'Ваш вопрос касается заявки {order}?'),
    ('RETURN-ASK', 'Вы обращаетесь по заявке {order}?'),
    ('RETURN-ASK', 'Правильно понимаю, вы снова по заявке {order}?'),
    ('RETURN-ASK', 'Уточните, пожалуйста: вопрос по заявке {order}?'),
    ('WW-ASK-CODE', 'Для проверки вывода пришлите, пожалуйста, ваш четырехзначный код'),
    ('WW-ASK-CODE', 'Напишите, пожалуйста, четырехзначный код вывода'),
    ('WW-ASK-CODE', 'Отправьте, пожалуйста, четырехзначный код вашего вывода'),
    ('WW-ASK-CODE', 'Подскажите, пожалуйста, ваш четырехзначный код вывода'),
    ('WW-ASK-CODE', 'Пришлите, пожалуйста, ваш четырехзначный код вывода'),
    ('WW<48-FACT', 'Ваш вывод в обработке, время ожидания зачисления — до 48 часов'),
    ('WW<48-FACT', 'Ваша заявка на вывод в обработке. Время ожидания зачисления — до 48 часов'),
    ('WW<48-FACT', 'Ваша заявка на вывод обрабатывается. Ожидайте зачисления, срок — до 48 часов'),
    ('WW<48-FACT', 'Заявка на вывод сейчас обрабатывается. Зачисление может занять до 48 часов'),
    ('WW<48-FACT', 'Заявка на вывод уже в работе. Срок зачисления — до 48 часов'),
    ('WW>48-DONE', 'Выплата успешно зачислена вам на карту, проверьте'),
    ('WW>48-DONE', 'Готово, выплата поступила вам на карту — проверьте'),
    ('WW>48-DONE', 'Средства зачислены вам на карту, проверьте, пожалуйста'),
    ('WW>48-DONE', 'Успешно зачислено на вашу карту, проверьте, пожалуйста'),
    ('WW>48-START', 'Ваша заявка уже передана в кассу, с нашей стороны делаем всё для ускорения выплаты. Ожидайте, сообщу результат'),
    ('WW>48-START', 'Информацию уже передали в кассу, со своей стороны делаем всё, чтобы ускорить выплату. Ожидайте, вернусь с ответом'),
    ('WW>48-START', 'Касса уже в курсе вашей заявки, делаем всё возможное, чтобы ускорить выплату. Ожидайте, вернусь с ответом'),
    ('WW>48-START', 'Передали информацию в кассу и работаем над ускорением выплаты. Ожидайте, пожалуйста, вернусь с ответом'),
    ('WW>48-START', 'Связались с кассой, делаем всё, чтобы выплата пришла быстрее. Ожидайте, пожалуйста, вернусь с ответом');

-- ---- the state of the engine --------------------------------------------------------------------------------------
CREATE TABLE as15_runs (
    appeal_id   bigint      PRIMARY KEY,         -- ts_appeals.id
    stage       text        NOT NULL REFERENCES as15_stages (code),
    stage_at    timestamptz NOT NULL DEFAULT now(),
    reply_at    timestamptz,                     -- a reply came: it is read after the silence of the player
    timeout_at  timestamptz,
    timer_at    timestamptz
);
CREATE INDEX as15_runs_due ON as15_runs (reply_at, timer_at);

CREATE TABLE as15_journal (
    id         bigserial   PRIMARY KEY,
    appeal_id  bigint      NOT NULL,
    field      text        NOT NULL,              -- stage, category, case_type, status, result
    before     text,
    after      text,
    note       text,
    at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX as15_journal_appeal ON as15_journal (appeal_id, id);

-- The debug mode /asd15: a row - it is on in the dialog.
CREATE TABLE as15_debug (
    tg_id       bigint      NOT NULL,          -- the tester
    account_id  bigint      NOT NULL,          -- the account of the dialog
    trace       boolean     NOT NULL DEFAULT false,  -- /asd15 trace: a line per step to the tester
    fast        boolean     NOT NULL DEFAULT false,  -- /asd15 fast: short timers
    as_tg       bigint,                        -- /asd15 as <TGID|MelID>: the deposits of this player too
    as_mel      text,
    since       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tg_id, account_id)
);

-- The variants a player has seen (AS_variants, D-AS-43).
CREATE TABLE as15_seen (
    tg_id  bigint      NOT NULL,
    pool   text        NOT NULL,
    text   text        NOT NULL,
    at     timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tg_id, pool, text)
);

-- ---- the views of the engine over ts_v_* + as15_runs; the triggers write through the functions of TS ----------------
CREATE VIEW as15_appeals AS
SELECT a.id, c.tg_id, c.account_id, a.category, a.case_type, r.stage, a.status, a.close_reason, a.fields, r.stage_at,
       r.reply_at, r.timeout_at, r.timer_at, a.last_msg_at, a.opened_at, a.closed_at, a.updated_at, a.debug, a.origin
FROM ts_v_appeals a
JOIN as15_runs r ON r.appeal_id = a.id
JOIN ts_v_appeal_channels c ON c.appeal_id = a.id AND c.active;

CREATE VIEW as15_messages AS
SELECT appeal_id, msg_id, msg_date, text, media_type, file_name, taken_at
FROM ts_v_appeal_messages WHERE direction = 'in';

CREATE FUNCTION as15_actor(p_origin text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE p_origin WHEN 'bot' THEN 'BS' ELSE 'AS15' END;
$$;

CREATE FUNCTION as15_appeals_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE aid bigint;
BEGIN
    aid := ts_open(NEW.tg_id, NEW.account_id, coalesce(NEW.origin, 'pool'), coalesce(NEW.debug, false), NEW.stage,
                   coalesce(NEW.fields, '{}'), NEW.category, NEW.case_type, coalesce(NEW.status, 'open'),
                   as15_actor(NEW.origin));
    INSERT INTO as15_runs (appeal_id, stage, stage_at, reply_at, timeout_at, timer_at)
    VALUES (aid, NEW.stage, coalesce(NEW.stage_at, now()), NEW.reply_at, NEW.timeout_at, NEW.timer_at);
    SELECT * INTO NEW FROM as15_appeals WHERE id = aid;
    RETURN NEW;
END $$;

CREATE FUNCTION as15_appeals_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.tg_id, NEW.account_id, NEW.id) IS DISTINCT FROM (OLD.tg_id, OLD.account_id, OLD.id) THEN
        RAISE EXCEPTION 'the channel of an appeal is changed by Ticket System only (ts_find_open, ts_merge)';
    END IF;
    IF (NEW.category, NEW.case_type, NEW.status, NEW.close_reason, NEW.closed_at, NEW.fields, NEW.last_msg_at,
        NEW.stage)
       IS DISTINCT FROM
       (OLD.category, OLD.case_type, OLD.status, OLD.close_reason, OLD.closed_at, OLD.fields, OLD.last_msg_at,
        OLD.stage) THEN
        PERFORM ts_update(OLD.id, NEW.category, NEW.case_type, NEW.status, NEW.close_reason, NEW.closed_at,
                          NEW.fields, NEW.last_msg_at, NEW.stage, as15_actor(OLD.origin));
    END IF;
    IF (NEW.stage, NEW.stage_at, NEW.reply_at, NEW.timeout_at, NEW.timer_at)
       IS DISTINCT FROM (OLD.stage, OLD.stage_at, OLD.reply_at, OLD.timeout_at, OLD.timer_at) THEN
        UPDATE as15_runs SET stage = NEW.stage, stage_at = NEW.stage_at, reply_at = NEW.reply_at,
                            timeout_at = NEW.timeout_at, timer_at = NEW.timer_at
        WHERE appeal_id = OLD.id;
    END IF;
    RETURN NEW;
END $$;

-- Only the appeals of the debug mode are deleted (/asd15 restart, /asd15 off).
CREATE FUNCTION as15_appeals_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT OLD.debug THEN
        RAISE EXCEPTION 'only a debug appeal is deleted (appeal %)', OLD.id;
    END IF;
    DELETE FROM as15_journal WHERE appeal_id = OLD.id;
    DELETE FROM as15_runs WHERE appeal_id = OLD.id;
    PERFORM ts_drop_debug(OLD.id);
    RETURN OLD;
END $$;

CREATE FUNCTION as15_messages_insert() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM ts_take(NEW.appeal_id, NULL, NULL, NEW.msg_id, NEW.msg_date, NEW.text, NEW.media_type, NEW.file_name,
                    'in', NEW.taken_at);
    RETURN NEW;
END $$;

-- The messages of a debug appeal go with it (ts_drop_debug); single ones are not deleted.
CREATE FUNCTION as15_messages_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RETURN OLD;
END $$;

CREATE TRIGGER as15_appeals_insert INSTEAD OF INSERT ON as15_appeals FOR EACH ROW EXECUTE FUNCTION as15_appeals_insert();
CREATE TRIGGER as15_appeals_update INSTEAD OF UPDATE ON as15_appeals FOR EACH ROW EXECUTE FUNCTION as15_appeals_update();
CREATE TRIGGER as15_appeals_delete INSTEAD OF DELETE ON as15_appeals FOR EACH ROW EXECUTE FUNCTION as15_appeals_delete();
CREATE TRIGGER as15_messages_insert INSTEAD OF INSERT ON as15_messages FOR EACH ROW
    EXECUTE FUNCTION as15_messages_insert();
CREATE TRIGGER as15_messages_delete INSTEAD OF DELETE ON as15_messages FOR EACH ROW
    EXECUTE FUNCTION as15_messages_delete();

-- ---- the contract (D-ARCH-1): other modules read only these views --------------------------------------------------
CREATE VIEW as15_v_appeals AS SELECT * FROM as15_appeals;
CREATE VIEW as15_v_messages AS SELECT * FROM as15_messages;
CREATE VIEW as15_v_categories AS SELECT * FROM as15_categories;
CREATE VIEW as15_v_case_types AS SELECT * FROM as15_case_types;
CREATE VIEW as15_v_stages AS SELECT * FROM as15_stages;
CREATE VIEW as15_v_debug AS SELECT * FROM as15_debug;
