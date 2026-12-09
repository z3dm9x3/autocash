-- Кейсы обращений из чатов Alex и Dmitry за 31 день (knowledge/cases_registry.md, D-AS-43, заказчик 2026-12-09):
-- консультация — вопросы, просьбы и возражения игрока;
-- категория NONTARGET «Не целевые» — услуги, которых сервис не оказывает (единая категория).
-- Только справочник типов: стадий, триггеров и шаблонов у них нет, поведение AS1 и botsup не меняется.
-- Номер в конце строки — номер кейса в реестре.

INSERT INTO as1_categories (code, title) VALUES
    ('NONTARGET', 'Не целевые');

INSERT INTO as1_case_types (code, category, level, class, title) VALUES
    ('DOP-REKV-BAD',        'DOP',       'exact', 'consultation', 'Выданы нерабочие реквизиты'),  -- 21
    ('WW-SENDER-ASKS',      'WW',        'exact', 'consultation', 'Отправитель выплаты просит вернуть часть (выплата пришла полностью)'),  -- 22
    ('DOP-PART-OK',         'DOP',       'exact', 'consultation', 'Игроку кажется, что зачислено не всё'),  -- 23
    ('DOP-NOPDF',           'DOP',       'exact', 'consultation', 'Нет PDF-чека'),  -- 24
    ('DOP-SUM-WHICH',       'DOP',       'exact', 'consultation', 'Какую сумму платить'),  -- 25
    ('DOP-REKV-SLOW',       'DOP',       'exact', 'consultation', 'Почему долго выдают реквизиты'),  -- 26
    ('DOP-REKV-MIN',        'DOP',       'exact', 'consultation', 'Нет кассы на его сумму'),  -- 27
    ('DOP-REKV-DIRECT',     'DOP',       'exact', 'consultation', 'Просит реквизиты у поддержки'),  -- 28
    ('DOP-OTHER-TG',        'DOP',       'exact', 'consultation', 'Заявка создана с другого Telegram'),  -- 29
    ('DOP-REFUND',          'DOP',       'exact', 'consultation', 'Хочет вернуть деньги на карту'),  -- 30
    ('DOP-BANK-STOP',       'DOP',       'exact', 'consultation', 'Банк остановил или отменил перевод'),  -- 31
    ('DOP-GONE',            'DOP',       'exact', 'consultation', 'Деньги «пропали» с баланса после зачисления'),  -- 32
    ('WW-PART-LT48',        'WW',        'exact', 'consultation', 'Вывод выплачен частично, 48 ч ещё не прошли'),  -- 33
    ('WW-CANCEL',           'WW',        'exact', 'consultation', 'Просит отменить вывод'),  -- 34
    ('WW-CANCEL-REST',      'WW',        'exact', 'consultation', 'Просит вернуть остаток на баланс'),  -- 35
    ('WW-CANCEL-PAID',      'WW',        'exact', 'consultation', 'Просит отменить уже выплаченный вывод'),  -- 36
    ('WW-MODER',            'WW',        'exact', 'consultation', 'Вопрос о модерации вывода на сайте'),  -- 37
    ('WW-WHERE-CODE',       'WW',        'exact', 'consultation', 'Где взять код вывода'),  -- 38
    ('WW-OK-NOT-PAID',      'WW',        'exact', 'consultation', 'Принял «Операция выполнена» за выплату'),  -- 39
    ('WW-WHO-SENT',         'WW',        'exact', 'consultation', 'Кто прислал деньги'),  -- 40
    ('WW-BANK-ALERT',       'WW',        'exact', 'consultation', 'После выплаты пришло сообщение от банка'),  -- 41
    ('WW-VERIF',            'WW',        'exact', 'consultation', 'Верификация, смена данных аккаунта'),  -- 42
    ('WW-2FA',              'WW',        'exact', 'consultation', 'Нет доступа к 2FA'),  -- 43
    ('WW-OVER-LIMIT',       'WW',        'exact', 'consultation', 'Нет кассы на его сумму вывода'),  -- 44
    ('WW-NO-KASSA',         'WW',        'exact', 'consultation', 'В боте нет кассы для вывода'),  -- 45
    ('WW-WHICH-KASSA',      'WW',        'exact', 'consultation', 'Через какую кассу пополнял'),  -- 46
    ('WW-CITY',             'WW',        'exact', 'consultation', 'Какой город выбрать'),  -- 47
    ('WW-CURRENCY',         'WW',        'exact', 'consultation', 'Вывод в валюте или криптовалюте'),  -- 48
    ('WW-SECOND-OK',        'WW',        'exact', 'consultation', 'Можно ли создать ещё вывод'),  -- 49
    ('WW-48-OR-24',         'WW',        'exact', 'consultation', 'Срок 24 или 48 ч'),  -- 50
    ('WW-AFTER-48',         'WW',        'exact', 'consultation', 'Что будет после 48 ч'),  -- 51
    ('WW-TODAY',            'WW',        'exact', 'consultation', 'Придут ли сегодня'),  -- 52
    ('PROMO-COMP-ASK',      'PROMO',     'exact', 'consultation', 'Просит фрибет или компенсацию'),  -- 53
    ('PROMO-COMP-TERMS',    'PROMO',     'exact', 'consultation', 'Условия фрибета или фриспинов'),  -- 54
    ('PROMO-COMP-SHORT',    'PROMO',     'exact', 'consultation', 'Компенсация меньше обещанной'),  -- 55
    ('PROMO-COMP-WHERE',    'PROMO',     'exact', 'consultation', 'Где увидеть фрибет'),  -- 56
    ('PROMO-REF',           'PROMO',     'exact', 'consultation', 'Не начислен бонус за друга'),  -- 57
    ('PROMO-WEEKLY',        'PROMO',     'exact', 'consultation', 'Не начислен еженедельный бонус или кешбек'),  -- 58
    ('PROMO-DEP',           'PROMO',     'exact', 'consultation', 'Не начислен бонус к депозиту'),  -- 59
    ('PROMO-STORE-CODE',    'PROMO',     'exact', 'consultation', 'Купленный промокод не применился'),  -- 60
    ('PROMO-CODE-DELAY',    'PROMO',     'exact', 'consultation', 'Почему промокод зачисляется 12 ч'),  -- 61
    ('PROMO-WINNER',        'PROMO',     'exact', 'consultation', 'Есть ли он в списке победителей'),  -- 62
    ('PROMO-TICKET',        'PROMO',     'exact', 'consultation', 'Билеты GOLD / PLATINUM, розыгрыш'),  -- 63
    ('OTHER-CONTACT-KASSA', 'OTHER',     'exact', 'consultation', 'Просит контакт кассы'),  -- 64
    ('OTHER-CONTACT-BOSS',  'OTHER',     'exact', 'consultation', 'Просит контакт менеджера / человека'),  -- 65
    ('OTHER-REDIRECT',      'OTHER',     'exact', 'consultation', 'Пришёл по направлению коллеги'),  -- 66
    ('OTHER-DOMAIN',        'OTHER',     'exact', 'consultation', 'Актуальный домен'),  -- 67
    ('OTHER-VPN',           'OTHER',     'exact', 'consultation', 'Не пускает на сайт без VPN'),  -- 68
    ('OTHER-LANG',          'OTHER',     'exact', 'consultation', 'Пишет не по-русски'),  -- 69
    ('OTHER-JOB',           'OTHER',     'exact', 'consultation', 'Вакансия в поддержке'),  -- 70
    ('OTHER-PARTNER',       'OTHER',     'exact', 'consultation', 'Сотрудничество, P2P-панель'),  -- 71
    ('OTHER-FRAUD',         'OTHER',     'exact', 'consultation', 'Жалоба на мошенника'),  -- 72
    ('OTHER-AGGR',          'OTHER',     'exact', 'consultation', 'Возражения: «почему так долго», «игнорируете»'),  -- 73
    ('OTHER-THREAT',        'OTHER',     'exact', 'consultation', 'Угроза жалобой или уходом'),  -- 74
    ('OTHER-NOTIFY',        'OTHER',     'exact', 'consultation', 'Придёт ли уведомление'),  -- 75
    ('OTHER-HOURS',         'OTHER',     'exact', 'consultation', 'Часы работы поддержки'),  -- 76
    ('OTHER-WEEKEND',       'OTHER',     'exact', 'consultation', 'Работают ли кассы в выходные'),  -- 77
    ('OTHER-FEE',           'OTHER',     'exact', 'consultation', 'Комиссия банка при пополнении'),  -- 78
    ('OTHER-BOT-BROKEN',    'OTHER',     'exact', 'consultation', 'Не работает бот кассы'),  -- 79
    ('OTHER-BALANCE',       'OTHER',     'exact', 'consultation', 'Баланс по номеру телефона'),  -- 80
    ('OTHER-SPEEDUP',       'OTHER',     'exact', 'consultation', 'Просит ускорить выплату или зачисление'),  -- 81
    ('BLOCK-SITE',          'NONTARGET', 'exact', 'consultation', 'Аккаунт на сайте заблокирован'),  -- 82
    ('BLOCK-BANK-CARD',     'NONTARGET', 'exact', 'consultation', 'Банк блокирует карту игрока из-за переводов (если по депозиту)');  -- 83
