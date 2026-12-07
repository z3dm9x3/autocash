-- orders: the MelID written with spaces between the thousands (D-ORDERS-15). From 2025-08 to 2026-02 the kassa
-- platform bot wrote «Номер счёта: 1 296 891 213»; the parser took the digits up to the first space («1»), and the
-- cut MelIDs («1», «89», «599» …) joined thousands of players into one. The groups are joined into one number
-- before the parser (orders_parse_card is not touched): «1 296 891 213» -> «1296891213». A space, a no-break
-- space (U+00A0) and a narrow no-break space (U+202F) are taken as the separator.

CREATE FUNCTION orders_mel_spaced(t text) RETURNS text LANGUAGE plpgsql IMMUTABLE AS $$
DECLARE
    sep constant text := '[ ' || chr(160) || chr(8239) || ']';
    pat text := '(^|\n)(Номер счёта:[ \t]*\[?)([0-9]{1,3}(?:' || sep || '[0-9]{3})+)(?![0-9])';
    m text[];
BEGIN
    IF t IS NULL THEN
        RETURN t;
    END IF;
    m := regexp_match(t, pat);
    IF m IS NULL THEN
        RETURN t;
    END IF;
    RETURN regexp_replace(t, pat, m[1] || m[2] || regexp_replace(m[3], '[^0-9]', '', 'g'));
END $$;

CREATE OR REPLACE FUNCTION orders_parse(t text, media text) RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
    SELECT orders_parse_card(orders_mel_spaced(orders_ids_old_form(t)), media) - 'user_type'
$$;
