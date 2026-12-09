-- CK (customer, 2026-12-08, D-CK-7..9): sup cards only by 👀 of anyone, withdrawals as cards too; a link to the
-- request in every card; failcheck: the auto reason, a reissue of a card that can not be edited any more, the board
-- of failcheck (≤1000 / >1000) and 🕊 that makes a card inactive.

ALTER TABLE ck_cards ADD COLUMN kind      text NOT NULL DEFAULT 'deposit' CHECK (kind IN ('deposit', 'withdrawal'));
ALTER TABLE ck_cards ADD COLUMN code      text;          -- a withdrawal: «Код» of the request
ALTER TABLE ck_cards ADD COLUMN src_chat  bigint;        -- the request card in the kassa (the link of «Заявка»)
ALTER TABLE ck_cards ADD COLUMN src_msg   bigint;
ALTER TABLE ck_cards ADD COLUMN posted_at timestamptz;   -- when the message of the card now was sent (48 h of edits)
ALTER TABLE ck_cards ADD COLUMN dove_at   timestamptz;   -- failcheck: 🕊 on the card - inactive, struck on the board
UPDATE ck_cards SET posted_at = created_at WHERE card_msg_id IS NOT NULL;
