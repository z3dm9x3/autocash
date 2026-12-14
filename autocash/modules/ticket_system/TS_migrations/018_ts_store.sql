-- TZ-13 part 3 (D-TS-17, D-TS-18): Ticket System keeps the appeals and the tickets; Autosup 1.0 and the bot only
-- process them. An appeal belongs to the player; its dialogs are channels (TGID + account of the pool / bot).

-- 1. The data of Autosup 0.5 and of the old TS: an archive ts_legacy_*, read only (TZ-13 3.1, part 5).
--    ts_order_marks (the flag «appeal» of an order, D-TS-16) stays as it is.
DROP VIEW IF EXISTS ts_v_tickets;
CREATE OR REPLACE FUNCTION ts_legacy_name(p_name text) RETURNS text LANGUAGE sql IMMUTABLE AS $$
    SELECT left(CASE WHEN p_name LIKE 'ts\_%' THEN 'ts_legacy_' || substr(p_name, 4) ELSE 'ts_legacy_' || p_name END,
                63);
$$;

DO $$
DECLARE
    t text;
    target text;
    r record;
BEGIN
    FOREACH t IN ARRAY ARRAY['ts_appeal_messages', 'ts_ticket_proofs', 'ts_ticket_deposits', 'ts_tickets', 'ts_journal',
                             'ts_stage_journal', 'ts_appeals', 'ts_stages', 'ts_case_types', 'ts_sources', 'ts_map',
                             'as_dialogs', 'as_settings', 'as_openings', 'as_pending', 'as_away',
                             'as_account_settings'] LOOP
        target := ts_legacy_name(t);
        IF to_regclass(t) IS NOT NULL AND to_regclass(target) IS NULL THEN
            -- its indexes and sequences too: the new tables take the old names
            FOR r IN SELECT c.relname, c.relkind FROM pg_class c
                     WHERE c.oid IN (SELECT indexrelid FROM pg_index WHERE indrelid = t::regclass
                                     UNION SELECT objid FROM pg_depend WHERE refobjid = t::regclass
                                       AND classid = 'pg_class'::regclass AND deptype IN ('a', 'i'))
                       AND c.relkind IN ('i', 'S') LOOP
                IF to_regclass(ts_legacy_name(r.relname)) IS NULL THEN
                    EXECUTE format('ALTER %s %I RENAME TO %I', CASE r.relkind WHEN 'S' THEN 'SEQUENCE' ELSE 'INDEX' END,
                                   r.relname, ts_legacy_name(r.relname));
                END IF;
            END LOOP;
            EXECUTE format('ALTER TABLE %I RENAME TO %I', t, target);
        END IF;
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION ts_legacy_readonly() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the archive %.% is read only (TZ-13, D-TS-17)', TG_TABLE_SCHEMA, TG_TABLE_NAME;
END $$;

DO $$
DECLARE r record;
BEGIN
    FOR r IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = current_schema() AND c.relkind = 'r' AND c.relname LIKE 'ts\_legacy\_%' LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS ts_legacy_readonly ON %I', r.relname);
        EXECUTE format('CREATE TRIGGER ts_legacy_readonly BEFORE INSERT OR UPDATE OR DELETE ON %I '
                       'FOR EACH STATEMENT EXECUTE FUNCTION ts_legacy_readonly()', r.relname);
    END LOOP;
END $$;

-- 2. The store.
CREATE TABLE ts_appeals (
    id            bigserial   PRIMARY KEY,
    player_id     bigint,                          -- players (PlayerID), NULL while not known
    category      text        NOT NULL DEFAULT 'N/A',
    class         text,                            -- consultation / problem
    case_type     text        NOT NULL DEFAULT 'N/A',
    status        text        NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'operator', 'closed', 'merged')),
    step          int,                             -- 1..7 (D-CASE-1)
    stage         text,                            -- the code of the stage, for the reports
    subject_kind  text        CHECK (subject_kind IN ('deposit', 'withdrawal')),
    subject_id    text,                            -- the order: deposit id, or «chat:msg» of a withdrawal
    fields        jsonb       NOT NULL DEFAULT '{}',
    origin        text        NOT NULL DEFAULT 'pool' CHECK (origin IN ('pool', 'bot')),
    debug         boolean     NOT NULL DEFAULT false,
    opened_at     timestamptz NOT NULL DEFAULT now(),
    last_msg_at   timestamptz,
    closed_at     timestamptz,
    close_reason  text,
    merged_into   bigint      REFERENCES ts_appeals (id),
    updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ts_appeals_subject ON ts_appeals (subject_kind, subject_id) WHERE status IN ('open', 'operator');
CREATE INDEX ts_appeals_player ON ts_appeals (player_id, opened_at);
CREATE INDEX ts_appeals_opened ON ts_appeals (opened_at);

CREATE TABLE ts_appeal_channels (
    appeal_id    bigint      NOT NULL REFERENCES ts_appeals (id),
    kind         text        NOT NULL DEFAULT 'pool' CHECK (kind IN ('pool', 'bot')),
    tg_id        bigint      NOT NULL,
    account_id   bigint      NOT NULL,
    joined_at    timestamptz NOT NULL DEFAULT now(),
    last_msg_at  timestamptz,
    active       boolean     NOT NULL DEFAULT true,  -- the channel the player wrote last: it answers (TZ-13 3.4.5)
    open         boolean     NOT NULL DEFAULT true,  -- the appeal is open (open / operator)
    PRIMARY KEY (appeal_id, tg_id, account_id)
);
-- One open appeal per channel (as before: one per player and account).
CREATE UNIQUE INDEX ts_appeal_channels_open ON ts_appeal_channels (tg_id, account_id) WHERE open;
CREATE INDEX ts_appeal_channels_dialog ON ts_appeal_channels (tg_id, account_id);
CREATE UNIQUE INDEX ts_appeal_channels_active ON ts_appeal_channels (appeal_id) WHERE active;

CREATE TABLE ts_appeal_messages (
    appeal_id   bigint      NOT NULL REFERENCES ts_appeals (id),
    tg_id       bigint      NOT NULL,
    account_id  bigint      NOT NULL,
    msg_id      bigint      NOT NULL,
    msg_date    timestamptz NOT NULL,
    direction   text        NOT NULL DEFAULT 'in' CHECK (direction IN ('in', 'out')),
    text        text        NOT NULL DEFAULT '',
    media_type  text,
    file_name   text,
    taken_at    timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (appeal_id, tg_id, account_id, msg_id, direction)
);

CREATE TABLE ts_journal (
    id         bigserial   PRIMARY KEY,
    entity     text        NOT NULL,             -- appeal / ticket
    entity_id  bigint      NOT NULL,
    field      text        NOT NULL,
    before     text,
    after      text,
    actor      text        NOT NULL,             -- AS1 | BS | operator | CK | TS
    note       text,
    at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ts_journal_entity ON ts_journal (entity, entity_id, id);

-- The tickets: as before by their meaning (proofs, deposits of a ticket); new rows go to the new tables.
CREATE TABLE ts_tickets (LIKE ts_legacy_tickets INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING INDEXES);
CREATE TABLE ts_ticket_proofs (LIKE ts_legacy_ticket_proofs INCLUDING DEFAULTS INCLUDING CONSTRAINTS INCLUDING INDEXES);
CREATE TABLE ts_ticket_deposits (LIKE ts_legacy_ticket_deposits INCLUDING DEFAULTS INCLUDING CONSTRAINTS
                                 INCLUDING INDEXES);

-- 3. The API of the store (the only writer of the tables above).
CREATE OR REPLACE FUNCTION ts_note(p_entity text, p_id bigint, p_field text, p_before text, p_after text,
                                   p_actor text, p_note text DEFAULT NULL) RETURNS void LANGUAGE sql AS $$
    INSERT INTO ts_journal (entity, entity_id, field, before, after, actor, note)
    VALUES (p_entity, p_id, p_field, p_before, p_after, p_actor, p_note);
$$;

-- The subject of an appeal from its fields (the order found by the processor).
CREATE OR REPLACE FUNCTION ts_subject(p_fields jsonb, OUT kind text, OUT ident text) LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE WHEN p_fields ? 'deposit_id' THEN 'deposit'
                WHEN p_fields ? 'ww_chat' AND p_fields ? 'ww_msg' THEN 'withdrawal' END,
           CASE WHEN p_fields ? 'deposit_id' THEN p_fields->>'deposit_id'
                WHEN p_fields ? 'ww_chat' AND p_fields ? 'ww_msg' THEN (p_fields->>'ww_chat') || ':' || (p_fields->>'ww_msg')
           END;
$$;

CREATE OR REPLACE FUNCTION ts_player_of(p_tg bigint) RETURNS bigint LANGUAGE plpgsql STABLE AS $$
DECLARE pid bigint;
BEGIN
    IF to_regclass('players_v_nodes') IS NULL THEN
        RETURN NULL;
    END IF;
    EXECUTE 'SELECT player_id FROM players_v_nodes WHERE kind = ''tg'' AND value = $1 LIMIT 1' INTO pid
        USING p_tg::text;
    RETURN pid;
END $$;

-- A new appeal with its first channel.
CREATE OR REPLACE FUNCTION ts_open(p_tg bigint, p_account bigint, p_origin text, p_debug boolean, p_stage text,
                                   p_fields jsonb, p_category text, p_case_type text, p_status text,
                                   p_actor text) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
    aid bigint;
    s record;
BEGIN
    s := ts_subject(coalesce(p_fields, '{}'));
    INSERT INTO ts_appeals (player_id, category, case_type, status, stage, fields, origin, debug, subject_kind,
                            subject_id)
    VALUES (ts_player_of(p_tg), coalesce(p_category, 'N/A'), coalesce(p_case_type, 'N/A'), coalesce(p_status, 'open'),
            p_stage, coalesce(p_fields, '{}'), coalesce(p_origin, 'pool'), coalesce(p_debug, false), s.kind, s.ident)
    RETURNING id INTO aid;
    INSERT INTO ts_appeal_channels (appeal_id, kind, tg_id, account_id, open)
    VALUES (aid, coalesce(p_origin, 'pool'), p_tg, p_account, coalesce(p_status, 'open') IN ('open', 'operator'));
    PERFORM ts_note('appeal', aid, 'status', NULL, coalesce(p_status, 'open'), p_actor);
    RETURN aid;
END $$;

-- The open appeal of a channel (TZ-13 3.4.1): that channel becomes the active one.
CREATE OR REPLACE FUNCTION ts_find_open(p_tg bigint, p_account bigint) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE aid bigint;
BEGIN
    SELECT appeal_id INTO aid FROM ts_appeal_channels WHERE tg_id = p_tg AND account_id = p_account AND open;
    IF aid IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM ts_appeal_channels WHERE appeal_id = aid AND tg_id = p_tg
                       AND account_id = p_account AND active) THEN
            -- two statements: one active channel per appeal is a unique index, checked row by row
            UPDATE ts_appeal_channels SET active = false WHERE appeal_id = aid AND active;
            UPDATE ts_appeal_channels SET active = true WHERE appeal_id = aid AND tg_id = p_tg AND account_id = p_account;
        END IF;
    END IF;
    RETURN aid;
END $$;

-- A message of the player in the appeal; NULL channel: the active one of the appeal.
CREATE OR REPLACE FUNCTION ts_take(p_appeal bigint, p_tg bigint, p_account bigint, p_msg bigint, p_at timestamptz,
                                   p_text text, p_media text, p_file text, p_direction text DEFAULT 'in',
                                   p_taken timestamptz DEFAULT NULL)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE
    tg bigint := p_tg;
    acc bigint := p_account;
    n int;
BEGIN
    IF tg IS NULL OR acc IS NULL THEN
        SELECT tg_id, account_id INTO tg, acc FROM ts_appeal_channels WHERE appeal_id = p_appeal
        ORDER BY active DESC, last_msg_at DESC NULLS LAST, joined_at DESC LIMIT 1;
    END IF;
    IF tg IS NULL THEN
        RETURN false;  -- merged away: the message stays with the appeal it was merged into
    END IF;
    INSERT INTO ts_appeal_messages (appeal_id, tg_id, account_id, msg_id, msg_date, direction, text, media_type,
                                    file_name, taken_at)
    VALUES (p_appeal, tg, acc, p_msg, p_at, coalesce(p_direction, 'in'), coalesce(p_text, ''), p_media, p_file,
            coalesce(p_taken, clock_timestamp()))
    ON CONFLICT DO NOTHING;
    GET DIAGNOSTICS n = ROW_COUNT;
    IF coalesce(p_direction, 'in') = 'in' THEN
        UPDATE ts_appeal_channels SET last_msg_at = greatest(coalesce(last_msg_at, p_at), p_at)
        WHERE appeal_id = p_appeal AND tg_id = tg AND account_id = acc;
    END IF;
    RETURN n > 0;
END $$;

-- Two appeals of one order become one (TZ-13 3.4.3): the smaller number stays, channels and messages move.
CREATE OR REPLACE FUNCTION ts_merge(p_keep bigint, p_gone bigint, p_reason text, p_actor text)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF p_keep = p_gone THEN
        RETURN;
    END IF;
    UPDATE ts_appeal_channels SET active = false WHERE appeal_id IN (p_keep, p_gone) AND active;
    -- a channel of the gone appeal that the kept one has already (closed before): the old row goes
    DELETE FROM ts_appeal_channels k USING ts_appeal_channels g
    WHERE k.appeal_id = p_keep AND g.appeal_id = p_gone AND k.tg_id = g.tg_id AND k.account_id = g.account_id;
    UPDATE ts_appeal_channels SET appeal_id = p_keep WHERE appeal_id = p_gone;
    -- the channel where the player wrote last answers (TZ-13 3.4.5)
    UPDATE ts_appeal_channels SET active = true
    WHERE (appeal_id, tg_id, account_id) = (SELECT appeal_id, tg_id, account_id FROM ts_appeal_channels
                                            WHERE appeal_id = p_keep
                                            ORDER BY last_msg_at DESC NULLS LAST, joined_at DESC LIMIT 1);
    UPDATE ts_appeal_messages m SET appeal_id = p_keep WHERE m.appeal_id = p_gone AND NOT EXISTS (
        SELECT 1 FROM ts_appeal_messages x WHERE x.appeal_id = p_keep AND x.tg_id = m.tg_id
        AND x.account_id = m.account_id AND x.msg_id = m.msg_id AND x.direction = m.direction);
    UPDATE ts_appeals SET status = 'merged', merged_into = p_keep, closed_at = now(), close_reason = 'merged',
                          updated_at = now() WHERE id = p_gone;
    UPDATE ts_appeals SET updated_at = now() WHERE id = p_keep;
    PERFORM ts_note('appeal', p_gone, 'merged_into', NULL, p_keep::text, p_actor, p_reason);
    PERFORM ts_note('appeal', p_keep, 'merged_from', NULL, p_gone::text, p_actor, p_reason);
END $$;

-- A change of an appeal by its processor (AS1, the bot): case, status, fields; the subject follows the fields and
-- merges the appeal with another open one of the same order (of any player). Returns the appeal it was merged into.
CREATE OR REPLACE FUNCTION ts_update(p_id bigint, p_category text, p_case_type text, p_status text, p_close_reason text,
                                     p_closed_at timestamptz, p_fields jsonb, p_last_msg_at timestamptz, p_stage text,
                                     p_actor text) RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
    a ts_appeals;
    s record;
    other bigint;
    st text;
BEGIN
    SELECT * INTO a FROM ts_appeals WHERE id = p_id FOR UPDATE;
    IF NOT FOUND THEN
        RETURN NULL;
    END IF;
    st := CASE WHEN a.status = 'merged' THEN 'merged' ELSE coalesce(p_status, a.status) END;
    s := ts_subject(coalesce(p_fields, a.fields));
    UPDATE ts_appeals SET category = coalesce(p_category, category), case_type = coalesce(p_case_type, case_type),
                          status = st, close_reason = p_close_reason, closed_at = p_closed_at,
                          fields = coalesce(p_fields, fields), last_msg_at = p_last_msg_at, stage = p_stage,
                          subject_kind = s.kind, subject_id = s.ident, updated_at = now()
    WHERE id = p_id;
    IF a.status IS DISTINCT FROM st THEN
        PERFORM ts_note('appeal', p_id, 'status', a.status, st, p_actor, p_close_reason);
        UPDATE ts_appeal_channels SET open = (st IN ('open', 'operator')) WHERE appeal_id = p_id;
    END IF;
    IF a.category IS DISTINCT FROM coalesce(p_category, a.category) THEN
        PERFORM ts_note('appeal', p_id, 'category', a.category, p_category, p_actor);
    END IF;
    IF a.case_type IS DISTINCT FROM coalesce(p_case_type, a.case_type) THEN
        PERFORM ts_note('appeal', p_id, 'case_type', a.case_type, p_case_type, p_actor);
    END IF;
    IF s.kind IS NOT NULL AND (a.subject_kind, a.subject_id) IS DISTINCT FROM (s.kind, s.ident) THEN
        PERFORM ts_note('appeal', p_id, 'subject', a.subject_kind || ':' || a.subject_id, s.kind || ':' || s.ident,
                        p_actor);
        IF st IN ('open', 'operator') AND NOT a.debug THEN
            SELECT id INTO other FROM ts_appeals WHERE subject_kind = s.kind AND subject_id = s.ident
                AND status IN ('open', 'operator') AND id <> p_id AND NOT debug ORDER BY id LIMIT 1;
            IF other IS NOT NULL THEN
                PERFORM ts_merge(least(other, p_id), greatest(other, p_id), 'subject ' || s.kind || ':' || s.ident,
                                 p_actor);
                RETURN least(other, p_id);
            END IF;
        END IF;
    END IF;
    RETURN NULL;
END $$;

-- An appeal of the debug mode removed with its traces (AS1 /asd).
CREATE OR REPLACE FUNCTION ts_drop_debug(p_id bigint) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM ts_appeals WHERE id = p_id AND debug) THEN
        RETURN;
    END IF;
    DELETE FROM ts_appeal_messages WHERE appeal_id = p_id;
    DELETE FROM ts_appeal_channels WHERE appeal_id = p_id;
    DELETE FROM ts_journal WHERE entity = 'appeal' AND entity_id = p_id;
    UPDATE ts_appeals SET merged_into = NULL WHERE merged_into = p_id;
    DELETE FROM ts_appeals WHERE id = p_id;
END $$;

-- The appeals of another processor moved into the store with their numbers (TZ-13 3.6: AS1 017).
CREATE OR REPLACE FUNCTION ts_import(p_id bigint, p_tg bigint, p_account bigint, p_origin text, p_debug boolean,
                                     p_category text, p_case_type text, p_status text, p_stage text, p_fields jsonb,
                                     p_opened timestamptz, p_last timestamptz, p_closed timestamptz,
                                     p_reason text, p_updated timestamptz) RETURNS void LANGUAGE plpgsql AS $$
DECLARE s record;
BEGIN
    IF EXISTS (SELECT 1 FROM ts_appeals WHERE id = p_id) THEN
        RETURN;
    END IF;
    s := ts_subject(coalesce(p_fields, '{}'));
    INSERT INTO ts_appeals (id, player_id, category, case_type, status, stage, subject_kind, subject_id, fields,
                            origin, debug, opened_at, last_msg_at, closed_at, close_reason, updated_at)
    VALUES (p_id, ts_player_of(p_tg), p_category, p_case_type, p_status, p_stage, s.kind, s.ident, p_fields,
            p_origin, p_debug, p_opened, p_last, p_closed, p_reason, p_updated);
    INSERT INTO ts_appeal_channels (appeal_id, kind, tg_id, account_id, joined_at, last_msg_at, active, open)
    VALUES (p_id, p_origin, p_tg, p_account, p_opened, p_last, true, p_status IN ('open', 'operator'));
    PERFORM setval(pg_get_serial_sequence('ts_appeals', 'id'), greatest(p_id, (SELECT max(id) FROM ts_appeals)));
END $$;

-- 4. The contracts for the readers (ORS, EW, CK, IX, AS1, analytics, web): stable columns.
CREATE VIEW ts_v_appeals AS
SELECT id, player_id, category, class, case_type, status, step, stage, subject_kind, subject_id, fields, origin, debug,
       opened_at, last_msg_at, closed_at, close_reason, merged_into, updated_at
FROM ts_appeals;
CREATE VIEW ts_v_appeal_channels AS
SELECT appeal_id, kind, tg_id, account_id, joined_at, last_msg_at, active, open FROM ts_appeal_channels;
CREATE VIEW ts_v_appeal_messages AS
SELECT appeal_id, tg_id, account_id, msg_id, msg_date, direction, text, media_type, file_name, taken_at
FROM ts_appeal_messages;
-- The tickets of Autosup 0.5 stay visible to the readers (IX): `legacy` - of the archive.
CREATE VIEW ts_v_tickets AS
SELECT t.*, false AS legacy FROM ts_tickets t
UNION ALL
SELECT l.*, true AS legacy FROM ts_legacy_tickets l;
