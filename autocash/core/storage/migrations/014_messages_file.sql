-- Messages keep the name of an attached document (as the sender's client gave it) and whether the message is a
-- forwarded copy: modules read them by trace_id (orders: the file of a receipt, a forwarded card is not a card).
ALTER TABLE messages ADD COLUMN file_name text, ADD COLUMN forwarded boolean;
