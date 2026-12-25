-- Content of the site (D-CBC-25, 2026-12-24): the name and the colour of the button of a channel; pictures from the site.
ALTER TABLE cbc.runs
    ADD COLUMN button_text  text,                 -- NULL: «Участвовать»
    ADD COLUMN button_color text;                 -- success | primary | danger | default; NULL: success (green)
-- A picture uploaded on the site: its file waits in CBC Bank/uploads until its card is in cbcdb.
ALTER TABLE cbc.pics ADD COLUMN upload boolean NOT NULL DEFAULT false;
