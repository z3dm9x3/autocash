-- TZ-14 step 5.4 (D-ARCH-1): the data contract of Autosup 1.0 for the bot (BOT_card, botsup). Read only these views;
-- the writes are the functions of AS_api (debug mode, drive, the stack of the buttons of botsup).
CREATE OR REPLACE VIEW as1_v_appeals AS SELECT * FROM as1_appeals;
CREATE OR REPLACE VIEW as1_v_messages AS SELECT * FROM as1_messages;
CREATE OR REPLACE VIEW as1_v_categories AS SELECT * FROM as1_categories;
CREATE OR REPLACE VIEW as1_v_case_types AS SELECT * FROM as1_case_types;
CREATE OR REPLACE VIEW as1_v_stages AS SELECT * FROM as1_stages;
CREATE OR REPLACE VIEW as1_v_drive AS SELECT * FROM as1_drive;
