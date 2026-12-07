-- SS (customer, 2026-12-02, D-SS-11): the end of a /scan run is answered to the command itself:
-- «Сканирование завершено (<время>)» in reply to the message /scan, sent by the account that got it.
ALTER TABLE ss_runs ADD COLUMN reply_chat bigint, ADD COLUMN reply_msg bigint, ADD COLUMN reply_account bigint;
