-- A message PostgreSQL did not accept as it was (TZ-03, D-UPL-2): 'fixed' - stored after an automatic repair
-- (control characters, a too long text, numbers / dates out of range, features recomputed); 'skeleton' - only the
-- key fields were stored, the text is «[не принято базой]». NULL: stored as received. Details: table `errors`.
ALTER TABLE messages ADD COLUMN IF NOT EXISTS repaired text;
