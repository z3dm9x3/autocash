-- orders: the new form of the IDs in the messages of the kassa platform bot (customer, 2026-11-26: «в заявках
-- теперь пишется не ID = tgid и Номер счёта = melid, а TG = TGID, ID = Melid»). Observed in the live intake
-- from 2026-11-26 09:00 UTC:
--     [ДЕПОЗИТ …] / [ВЫВОД]   «Пользователь: @name TG: <TGID>»  and the line «ID: <MelID>»   (was «… ID: <TGID>»
--                             and «Номер счёта: <MelID>»)
--     [ДЕПОЗИТ ПОЛИГОН]       the line «TG: <TGID>» and the line «ID: <MelID>»                  (was «ID: <TGID>»)
--     «Реквизиты успешно отправлены пользователю TG <TGID>»                                     (was «… ID <TGID>»)
-- Both forms exist in the history, so both are read: a card with a «TG:» mark is of the new form. The parser of
-- the cards (orders_parse_card, 001) is not touched: the new form is turned into the old one before it, so
-- the scan of the old history and the live intake of the new cards give the same fields.

CREATE FUNCTION orders_ids_old_form(t text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN t ~ '(?:^|\n)(?:Пользователь:[^\n]*[ \t])?TG:[ \t]*[0-9]' THEN
            -- 1. the separate «ID:» line is the MelID; 2. «… TG: n» of the user line and 3. the «TG:» line are the TGID.
            regexp_replace(regexp_replace(regexp_replace(t,
                '(^|\n)ID:[ \t]*', '\1Номер счёта: ', 'g'),
                '(^|\n)(Пользователь:[^\n]*[ \t])TG:', '\1\2ID:', 'g'),
                '(^|\n)TG:[ \t]*', '\1ID: ', 'g')
        ELSE t
    END
$$;

CREATE OR REPLACE FUNCTION orders_parse(t text, media text) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
    SELECT orders_parse_card(orders_ids_old_form(t), media) - 'user_type'
$$;

-- The requisite answer: «пользователю ID <TGID>» (old) or «пользователю TG <TGID>» (new); Top Pay «TG: <TGID>».
CREATE OR REPLACE FUNCTION orders_parse_requisite(t text) RETURNS jsonb LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    m text[];
    f jsonb;
BEGIN
    IF t IS NULL THEN
        RETURN '{}';
    END IF;
    f := jsonb_build_object(
        'player', (regexp_match(t, '(?:пользователю (?:ID|TG)|(?:^|\n)TG:)[ \t]*([0-9]+)'))[1],
        'requisite', orders_line(t, '💳 Реквизиты:'),
        'bank', orders_line(t, '🏦 Банк:'),
        'recipient', nullif(orders_line(t, '📇 ФИО получателя:'), 'Не указан'),
        'bonus', orders_num((regexp_match(t, '(?:^|\n)Бонус:[ \t]*([0-9][0-9 ,.]*)'))[1]),
        'total', orders_num((regexp_match(t, '(?:^|\n)Итоговая сумма:[ \t]*([0-9][0-9 ,.]*)'))[1]));
    IF f->>'requisite' IS NULL THEN
        -- Top Pay: «💳 Sberbank •••• 6434 / —»
        m := regexp_match(t, '(?:^|\n)💳[ \t]*([^\n•]*?)[ \t]*(•+[ \t]*[0-9]+)');
        IF m IS NOT NULL THEN
            f := f || jsonb_build_object('requisite', m[2], 'bank', nullif(btrim(m[1]), ''));
        END IF;
    END IF;
    RETURN jsonb_strip_nulls(f);
END $$;
