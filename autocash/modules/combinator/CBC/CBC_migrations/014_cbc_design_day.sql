-- CBC (customer 2026-12-23, D-CBC-22): a picture of «Актуал матч» is named ддмм-ru-rucash / ддмм-ru-vip, and a send takes
-- the one of its own day. The columns used_* are not written any more.
ALTER TABLE cbc.design_files ADD COLUMN actual date;  -- the day the picture is for; NULL - made before, never sent
CREATE INDEX design_files_day ON cbc.design_files (series, actual);
UPDATE cbc.design_files SET actual = DATE '2026-12-25' WHERE name ~ '^2512[-_]ru[-_](rucash|vip)\.';
