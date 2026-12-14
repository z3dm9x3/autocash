-- TZ-13 part 3.6 (D-AS-45): the appeals of Autosup 1.0 and of the bot are kept by Ticket System (ts_appeals, channels,
-- messages); Autosup keeps only the state of its engine per appeal (as1_runs). Needs the TS store (TS 018): the module
-- migrates after ticket_system (Module.migrate_after).
--
-- as1_appeals and as1_messages stay as views of AS1 over the contracts of TS (ts_v_*) + as1_runs, with INSTEAD OF
-- triggers that write through the functions of TS: the engine reads and writes them as before. A row of as1_appeals is
-- the appeal with its active channel (where the player wrote last); an appeal merged into another has no channel and
-- is not in the view.

CREATE TABLE as1_runs (
    appeal_id   bigint      PRIMARY KEY,         -- ts_appeals.id
    stage       text        NOT NULL REFERENCES as1_stages (code),
    stage_at    timestamptz NOT NULL DEFAULT now(),
    reply_at    timestamptz,                     -- a reply came: it is read after the silence of the player
    timeout_at  timestamptz,
    timer_at    timestamptz
);
CREATE INDEX as1_runs_due ON as1_runs (reply_at, timer_at);

-- The numbers stay: TS takes the appeals with their ids (the map is the identity, for the logs and the journals).
CREATE TABLE as1_id_map (
    old_id  bigint PRIMARY KEY,
    new_id  bigint NOT NULL
);

SELECT ts_import(a.id, a.tg_id, a.account_id, a.origin, a.debug, a.category, a.case_type, a.status, a.stage, a.fields,
                 a.opened_at, a.last_msg_at, a.closed_at, a.close_reason, a.updated_at)
FROM as1_appeals a ORDER BY a.id;

SELECT ts_take(m.appeal_id, a.tg_id, a.account_id, m.msg_id, m.msg_date, m.text, m.media_type, m.file_name, 'in',
               m.taken_at)
FROM as1_messages m JOIN as1_appeals a ON a.id = m.appeal_id ORDER BY m.appeal_id, m.msg_id;

-- The business changes of the journal (status, case) go to the journal of TS too; as1_journal stays the journal of
-- the engine (stages, timers, errors of stages).
SELECT ts_note('appeal', j.appeal_id, j.field, j.before, j.after, CASE a.origin WHEN 'bot' THEN 'BS' ELSE 'AS1' END,
               j.note)
FROM as1_journal j JOIN as1_appeals a ON a.id = j.appeal_id
WHERE j.field IN ('status', 'category', 'case_type') ORDER BY j.id;

INSERT INTO as1_runs (appeal_id, stage, stage_at, reply_at, timeout_at, timer_at)
SELECT id, stage, stage_at, reply_at, timeout_at, timer_at FROM as1_appeals;
INSERT INTO as1_id_map (old_id, new_id) SELECT id, id FROM as1_appeals;

ALTER TABLE as1_journal DROP CONSTRAINT IF EXISTS as1_journal_appeal_id_fkey;
ALTER TABLE as1_messages RENAME TO as1_legacy_messages;
ALTER TABLE as1_appeals RENAME TO as1_legacy_appeals;

CREATE OR REPLACE FUNCTION as1_legacy_readonly() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the archive % is read only (TZ-13, D-AS-45)', TG_TABLE_NAME;
END $$;
CREATE TRIGGER as1_legacy_readonly BEFORE INSERT OR UPDATE OR DELETE ON as1_legacy_appeals
    FOR EACH STATEMENT EXECUTE FUNCTION as1_legacy_readonly();
CREATE TRIGGER as1_legacy_readonly BEFORE INSERT OR UPDATE OR DELETE ON as1_legacy_messages
    FOR EACH STATEMENT EXECUTE FUNCTION as1_legacy_readonly();

-- ---- the views of the engine ------------------------------------------------------------------------------------
CREATE VIEW as1_appeals AS
SELECT a.id, c.tg_id, c.account_id, a.category, a.case_type, r.stage, a.status, a.close_reason, a.fields, r.stage_at,
       r.reply_at, r.timeout_at, r.timer_at, a.last_msg_at, a.opened_at, a.closed_at, a.updated_at, a.debug, a.origin
FROM ts_v_appeals a
JOIN as1_runs r ON r.appeal_id = a.id
JOIN ts_v_appeal_channels c ON c.appeal_id = a.id AND c.active;

CREATE VIEW as1_messages AS
SELECT appeal_id, msg_id, msg_date, text, media_type, file_name, taken_at
FROM ts_v_appeal_messages WHERE direction = 'in';

CREATE OR REPLACE FUNCTION as1_actor(p_origin text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE p_origin WHEN 'bot' THEN 'BS' ELSE 'AS1' END;
$$;

CREATE OR REPLACE FUNCTION as1_appeals_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE aid bigint;
BEGIN
    aid := ts_open(NEW.tg_id, NEW.account_id, coalesce(NEW.origin, 'pool'), coalesce(NEW.debug, false), NEW.stage,
                   coalesce(NEW.fields, '{}'), NEW.category, NEW.case_type, coalesce(NEW.status, 'open'),
                   as1_actor(NEW.origin));
    INSERT INTO as1_runs (appeal_id, stage, stage_at, reply_at, timeout_at, timer_at)
    VALUES (aid, NEW.stage, coalesce(NEW.stage_at, now()), NEW.reply_at, NEW.timeout_at, NEW.timer_at);
    SELECT * INTO NEW FROM as1_appeals WHERE id = aid;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION as1_appeals_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.tg_id, NEW.account_id, NEW.id) IS DISTINCT FROM (OLD.tg_id, OLD.account_id, OLD.id) THEN
        RAISE EXCEPTION 'the channel of an appeal is changed by Ticket System only (ts_find_open, ts_merge)';
    END IF;
    IF (NEW.category, NEW.case_type, NEW.status, NEW.close_reason, NEW.closed_at, NEW.fields, NEW.last_msg_at,
        NEW.stage)
       IS DISTINCT FROM
       (OLD.category, OLD.case_type, OLD.status, OLD.close_reason, OLD.closed_at, OLD.fields, OLD.last_msg_at,
        OLD.stage) THEN
        PERFORM ts_update(OLD.id, NEW.category, NEW.case_type, NEW.status, NEW.close_reason, NEW.closed_at,
                          NEW.fields, NEW.last_msg_at, NEW.stage, as1_actor(OLD.origin));
    END IF;
    IF (NEW.stage, NEW.stage_at, NEW.reply_at, NEW.timeout_at, NEW.timer_at)
       IS DISTINCT FROM (OLD.stage, OLD.stage_at, OLD.reply_at, OLD.timeout_at, OLD.timer_at) THEN
        UPDATE as1_runs SET stage = NEW.stage, stage_at = NEW.stage_at, reply_at = NEW.reply_at,
                            timeout_at = NEW.timeout_at, timer_at = NEW.timer_at
        WHERE appeal_id = OLD.id;
    END IF;
    RETURN NEW;
END $$;

-- Only the appeals of the debug mode are deleted (/asd restart, /asd off).
CREATE OR REPLACE FUNCTION as1_appeals_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NOT OLD.debug THEN
        RAISE EXCEPTION 'only a debug appeal is deleted (appeal %)', OLD.id;
    END IF;
    DELETE FROM as1_journal WHERE appeal_id = OLD.id;
    DELETE FROM as1_runs WHERE appeal_id = OLD.id;
    PERFORM ts_drop_debug(OLD.id);
    RETURN OLD;
END $$;

CREATE OR REPLACE FUNCTION as1_messages_insert() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    PERFORM ts_take(NEW.appeal_id, NULL, NULL, NEW.msg_id, NEW.msg_date, NEW.text, NEW.media_type, NEW.file_name,
                    'in', NEW.taken_at);
    RETURN NEW;
END $$;

-- The messages of a debug appeal go with it (ts_drop_debug); single ones are not deleted.
CREATE OR REPLACE FUNCTION as1_messages_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RETURN OLD;
END $$;

CREATE TRIGGER as1_appeals_insert INSTEAD OF INSERT ON as1_appeals FOR EACH ROW EXECUTE FUNCTION as1_appeals_insert();
CREATE TRIGGER as1_appeals_update INSTEAD OF UPDATE ON as1_appeals FOR EACH ROW EXECUTE FUNCTION as1_appeals_update();
CREATE TRIGGER as1_appeals_delete INSTEAD OF DELETE ON as1_appeals FOR EACH ROW EXECUTE FUNCTION as1_appeals_delete();
CREATE TRIGGER as1_messages_insert INSTEAD OF INSERT ON as1_messages FOR EACH ROW
    EXECUTE FUNCTION as1_messages_insert();
CREATE TRIGGER as1_messages_delete INSTEAD OF DELETE ON as1_messages FOR EACH ROW
    EXECUTE FUNCTION as1_messages_delete();
