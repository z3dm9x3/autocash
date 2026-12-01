-- orders: attached files of the cards and the kassas named by their groups (orders_readme.md, D-ORDERS-8, D-ORDERS-9).
--   * a card keeps the kind of its attachment and the file name the sender's client gave (a receipt in PDF:
--     `receipt_20.11.2026.pdf`; a photo has no name); a deposit keeps the file of its receipt;
--   * a group of a kassa keeps its role (dop / ww) and the name of the kassa: the title without DOP / WW /
--     Withdraw / Выводы, so that the DOP and the WW group of one kassa have one name.

ALTER TABLE orders_deposit_messages ADD COLUMN media text, ADD COLUMN file_name text;
ALTER TABLE orders_deposits ADD COLUMN receipt_media text, ADD COLUMN receipt_file text;
ALTER TABLE orders_kassas ADD COLUMN kassa text, ADD COLUMN role text;

-- "RedWine Cash DOP" -> "RedWine Cash", "Wolf CASH (DOP)" -> "Wolf CASH", "Выводы Pulpy" -> "Pulpy",
-- "Trust Pay DOP #1" -> "Trust Pay #1", "❌Kamelot WW" -> "Kamelot". Explicit letter classes: the collation of
-- the database may not count Cyrillic as letters.
CREATE FUNCTION orders_kassa_name(t text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT nullif(btrim(regexp_replace(regexp_replace(
        regexp_replace(coalesce(t, ''), '^[^0-9A-Za-zА-Яа-яЁё]+', ''),
        '(^|[\s(\[]+)(dop|ww|withdraw|[Вв]ыводы|[Вв]ывод|ВЫВОДЫ|ВЫВОД)([\s)\]]+|$)', ' ', 'gi'), '\s+', ' ', 'g')), '')
$$;

UPDATE orders_kassas SET kassa = orders_kassa_name(title) WHERE kassa IS NULL;

-- The attachment of one card (a card must be stored already: orders_apply).
CREATE FUNCTION orders_set_file(p_chat bigint, p_msg bigint, p_media text, p_file text) RETURNS void
LANGUAGE sql AS $$
    UPDATE orders_deposit_messages SET media = nullif(p_media, ''), file_name = nullif(p_file, '')
    WHERE chat_id = p_chat AND msg_id = p_msg
      AND (media IS DISTINCT FROM nullif(p_media, '') OR file_name IS DISTINCT FROM nullif(p_file, ''))
$$;

-- The file of the receipt of a deposit: the receipt card the deposit takes (as orders_deposit_recompute does).
-- Does not depend on the order in which the cards came.
CREATE FUNCTION orders_deposit_files(p_id bigint) RETURNS void LANGUAGE sql AS $$
    UPDATE orders_deposits d SET receipt_media = r.media, receipt_file = r.file_name
    FROM (SELECT media, file_name FROM orders_deposit_messages WHERE deposit_id = p_id AND kind = 'receipt'
          ORDER BY (fields->>'outcome' IS NOT NULL) DESC, message_date DESC LIMIT 1) r
    WHERE d.deposit_id = p_id
      AND (d.receipt_media IS DISTINCT FROM r.media OR d.receipt_file IS DISTINCT FROM r.file_name)
$$;
