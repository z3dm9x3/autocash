-- orders: normalized requisites, the list of banks with aliases, the moment the matching of withdrawals starts
-- (orders_readme.md, D-ORDERS-13, D-ORDERS-14; customer 2026-12-01).
--   * a requisite is kept as is (AGENTS.md, invariant 8); its normal form is computed: a phone -> 7XXXXXXXXXX
--     (+7 / 8 / 10 digits from 9), a card -> its digits; a masked requisite (Top Pay «•••• 6434») or anything else
--     has none and is never matched;
--   * a bank is a canonical bank and its aliases. The key of an alias: lower case, ё -> е, letters and digits only
--     («Т-Банк», «т банк», «ТБАНК» -> «тбанк»). A text with no alias is a new bank of its own until somebody
--     answers its notice in `logs` with an alias of a known bank: then it becomes an alias of that bank;
--   * withdrawals are matched with deposits only from the moment of this update (orders_match_since).

-- ---- requisites ---------------------------------------------------------------------------------------------
CREATE FUNCTION orders_req_norm(t text) RETURNS text LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    m text[];
BEGIN
    IF t IS NULL OR t ~ '•' THEN
        RETURN NULL;                                      -- empty, or masked (Top Pay): never matched
    END IF;
    -- A card: 16 digits in groups of 4, or 16-19 digits in one number.
    m := regexp_match(t, '(?:^|[^0-9])([0-9]{4})[ -]?([0-9]{4})[ -]?([0-9]{4})[ -]?([0-9]{4})(?:[^0-9]|$)');
    IF m IS NOT NULL THEN
        RETURN m[1] || m[2] || m[3] || m[4];
    END IF;
    m := regexp_match(t, '(?:^|[^0-9])([0-9]{17,19})(?:[^0-9]|$)');
    IF m IS NOT NULL THEN
        RETURN m[1];
    END IF;
    -- A phone: +7 / 7 / 8 and 10 digits with any spaces, brackets and dashes; or 10 digits from 9.
    m := regexp_match(t, '(?:^|[^0-9])\+?[78][ ()-]*([0-9]{3})[ ()-]*([0-9]{3})[ -]*([0-9]{2})[ -]*([0-9]{2})(?:[^0-9]|$)');
    IF m IS NOT NULL THEN
        RETURN '7' || m[1] || m[2] || m[3] || m[4];
    END IF;
    m := regexp_match(t, '(?:^|[^0-9])\(?(9[0-9]{2})[ ()-]*([0-9]{3})[ -]*([0-9]{2})[ -]*([0-9]{2})(?:[^0-9]|$)');
    IF m IS NOT NULL THEN
        RETURN '7' || m[1] || m[2] || m[3] || m[4];
    END IF;
    RETURN NULL;
END $$;

-- ---- banks -------------------------------------------------------------------------------------------------
-- Cyrillic is lowered by translate: lower() of a database with the collation C leaves it as it is.
CREATE FUNCTION orders_bank_key(t text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT nullif(regexp_replace(replace(lower(translate(coalesce(t, ''),
        'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ', 'абвгдеёжзийклмнопрстуфхцчшщъыьэюя')), 'ё', 'е'),
        '[^a-zа-я0-9]', '', 'g'), '')
$$;

-- state: known - a canonical bank; new - a text without an alias, waiting for an answer in `logs`; merged - a new
-- bank that became an alias of `merged_into`.
CREATE TABLE orders_banks (
    bank_id     serial      PRIMARY KEY,
    name        text        NOT NULL,
    state       text        NOT NULL DEFAULT 'known' CHECK (state IN ('known', 'new', 'merged')),
    merged_into int         REFERENCES orders_banks (bank_id),
    first_chat  bigint,                             -- new: the card where it was seen first
    first_msg   bigint,
    notice_task bigint,                             -- new: the Outbox task of its notice in `logs`
    created_at  timestamptz NOT NULL DEFAULT now(),
    merged_at   timestamptz,
    merged_by   bigint
);
CREATE UNIQUE INDEX orders_banks_known ON orders_banks (lower(name)) WHERE state = 'known';
CREATE INDEX orders_banks_notice ON orders_banks (notice_task) WHERE notice_task IS NOT NULL;

CREATE TABLE orders_bank_aliases (
    alias      text        PRIMARY KEY,             -- orders_bank_key of the text
    bank_id    int         NOT NULL REFERENCES orders_banks (bank_id),
    source     text        NOT NULL,                -- seed, card (a new bank), reply (an answer in logs)
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX orders_bank_aliases_bank ON orders_bank_aliases (bank_id);
CREATE INDEX orders_withdrawals_bank_key ON orders_withdrawals (orders_bank_key(bank));

-- The common banks and the ways players write them.
WITH seed(name, aliases) AS (VALUES
    ('Сбербанк', ARRAY['сбер', 'сбербанк', 'сбербанкроссии', 'сбрбанк', 'сбербанконлайн', 'sber', 'sberbank', 'сб']),
    ('Т-Банк', ARRAY['тбанк', 'т', 'tbank', 'тинькофф', 'тинькоф', 'тинькофбанк', 'тинькоффбанк', 'тиньков',
                     'тинек', 'тинькоф', 'tinkoff', 'tinkof', 'tinkoffbank']),
    ('Альфа-Банк', ARRAY['альфа', 'альфабанк', 'альфобанк', 'alfa', 'alfabank', 'alpha', 'alphabank']),
    ('ВТБ', ARRAY['втб', 'втббанк', 'vtb', 'vtbbank']),
    ('Озон Банк', ARRAY['озон', 'озонбанк', 'ozon', 'ozonbank']),
    ('Райффайзенбанк', ARRAY['райффайзен', 'райффайзенбанк', 'райфайзен', 'райфайзенбанк', 'райф', 'raiffeisen']),
    ('Газпромбанк', ARRAY['газпромбанк', 'газпром', 'гпб', 'gazprombank']),
    ('Совкомбанк', ARRAY['совкомбанк', 'совком', 'халва', 'sovcombank']),
    ('Почта Банк', ARRAY['почтабанк', 'почта', 'pochtabank']),
    ('МТС Банк', ARRAY['мтсбанк', 'мтс', 'mtsbank']),
    ('Яндекс Банк', ARRAY['яндексбанк', 'яндекс', 'yandexbank', 'yandex']),
    ('Россельхозбанк', ARRAY['россельхозбанк', 'россельхоз', 'рсхб']),
    ('Промсвязьбанк', ARRAY['промсвязьбанк', 'промсвязь', 'псб', 'psb']),
    ('Банк Открытие', ARRAY['открытие', 'банкоткрытие']),
    ('Уралсиб', ARRAY['уралсиб', 'уралсиббанк']),
    ('ОТП Банк', ARRAY['отпбанк', 'отп', 'otpbank', 'otp']),
    ('Хоум Банк', ARRAY['хоумбанк', 'хоумкредит', 'хоум', 'homecredit']),
    ('Ак Барс Банк', ARRAY['акбарс', 'акбарсбанк']),
    ('МКБ', ARRAY['мкб', 'московскийкредитныйбанк']),
    ('Русский Стандарт', ARRAY['русскийстандарт']),
    ('Ренессанс Банк', ARRAY['ренессанс', 'ренессансбанк', 'ренессанскредит']),
    ('Wildberries Банк', ARRAY['wildberries', 'wildberriesбанк', 'wb', 'wbбанк', 'вб', 'вббанк', 'вайлдберриз']),
    ('ЮMoney', ARRAY['юмани', 'yoomoney', 'юmoney'])
), banks AS (
    INSERT INTO orders_banks (name, state) SELECT name, 'known' FROM seed RETURNING bank_id, name
)
INSERT INTO orders_bank_aliases (alias, bank_id, source)
SELECT DISTINCT ON (a) a, b.bank_id, 'seed'
FROM banks b JOIN seed s ON s.name = b.name, unnest(s.aliases || orders_bank_key(s.name)) a
WHERE a IS NOT NULL
ON CONFLICT (alias) DO NOTHING;

-- The bank of a text: its canonical bank (merged banks lead to theirs), NULL without an alias.
CREATE FUNCTION orders_bank_of(t text) RETURNS int LANGUAGE sql STABLE AS $$
    SELECT coalesce(b.merged_into, b.bank_id) FROM orders_bank_aliases a JOIN orders_banks b ON b.bank_id = a.bank_id
    WHERE a.alias = orders_bank_key(t)
$$;

-- A bank written by a player: known -> {bank_id, new: false}; no alias -> a new bank of its own (once), and
-- {bank_id, new: true}; no letters at all -> NULL.
CREATE FUNCTION orders_bank_note(t text, p_chat bigint, p_msg bigint) RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE
    k  text := orders_bank_key(t);
    id int;
BEGIN
    IF k IS NULL THEN
        RETURN NULL;
    END IF;
    id := orders_bank_of(t);
    IF id IS NOT NULL THEN
        RETURN jsonb_build_object('bank_id', id, 'new', false);
    END IF;
    INSERT INTO orders_banks (name, state, first_chat, first_msg) VALUES (btrim(t), 'new', p_chat, p_msg)
    RETURNING bank_id INTO id;
    INSERT INTO orders_bank_aliases (alias, bank_id, source) VALUES (k, id, 'card') ON CONFLICT (alias) DO NOTHING;
    IF NOT FOUND THEN                                     -- written meanwhile by another card
        DELETE FROM orders_banks WHERE bank_id = id;
        RETURN jsonb_build_object('bank_id', orders_bank_of(t), 'new', false);
    END IF;
    RETURN jsonb_build_object('bank_id', id, 'new', true);
END $$;

-- A new bank becomes an alias of the bank of `p_alias` (an answer to its notice); its aliases go along.
-- Returns the target bank, or NULL: the alias is unknown, or it leads to the new bank itself.
CREATE FUNCTION orders_bank_merge(p_bank int, p_alias text, p_by bigint) RETURNS int LANGUAGE plpgsql AS $$
DECLARE
    target int := orders_bank_of(p_alias);
BEGIN
    IF target IS NULL OR target = p_bank
       OR NOT EXISTS (SELECT 1 FROM orders_banks WHERE bank_id = p_bank AND state = 'new') THEN
        RETURN NULL;
    END IF;
    UPDATE orders_bank_aliases SET bank_id = target, source = 'reply' WHERE bank_id = p_bank;
    UPDATE orders_banks SET state = 'merged', merged_into = target, merged_at = now(), merged_by = p_by
    WHERE bank_id = p_bank AND state = 'new';
    UPDATE orders_banks SET merged_into = target WHERE merged_into = p_bank;
    RETURN target;
END $$;

-- ---- the matching of withdrawals and deposits starts now (D-ORDERS-14) ---------------------------------------
CREATE TABLE orders_match_settings (
    id    int         PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    since timestamptz NOT NULL
);
INSERT INTO orders_match_settings (id, since) VALUES (1, now());
CREATE INDEX orders_deposits_requisite_at ON orders_deposits (requisite_at);
