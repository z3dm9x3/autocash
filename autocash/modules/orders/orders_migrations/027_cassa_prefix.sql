-- orders (customer 2026-12-23, D-ORDERS-31): one kassa has several groups named with an addition («Favorit-2 DOP»,
-- «Favorit-3 DOP», «Favorit night dop»). A name marked `prefix` takes every new DOP group whose name begins with it.
-- An exact name of any kassa wins; of several prefixes - the longest. A WW group still needs an exact name.
ALTER TABLE orders_cassa_names ADD COLUMN prefix boolean NOT NULL DEFAULT false;

CREATE OR REPLACE FUNCTION orders_kassas_cassa() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_name text;
    v_key  text;
    v_new  int;
BEGIN
    IF NEW.no_cassa OR NEW.role IS NULL OR NEW.role NOT IN ('dop', 'ww') THEN
        NEW.cassa_id := NULL;
        RETURN NEW;
    END IF;
    IF NEW.cassa_id IS NULL THEN
        v_name := coalesce(NEW.kassa, orders_kassa_name(NEW.title));
        v_key := orders_cassa_key(v_name);
        IF v_key IS NULL THEN
            RETURN NEW;
        END IF;
        SELECT cassa_id INTO NEW.cassa_id FROM orders_cassa_names WHERE key = v_key;
        IF NEW.cassa_id IS NULL AND NEW.role = 'dop' THEN
            SELECT cassa_id INTO NEW.cassa_id FROM orders_cassa_names
             WHERE prefix AND starts_with(v_key, key) ORDER BY length(key) DESC LIMIT 1;
        END IF;
        IF NEW.cassa_id IS NULL THEN
            INSERT INTO orders_cassa DEFAULT VALUES RETURNING cassa_id INTO v_new;
            INSERT INTO orders_cassa_names (cassa_id, pos, name) VALUES (v_new, 1, v_name) ON CONFLICT (key) DO NOTHING;
            IF FOUND THEN
                NEW.cassa_id := v_new;
            ELSE  -- another transaction made it first
                DELETE FROM orders_cassa WHERE cassa_id = v_new;
                SELECT cassa_id INTO NEW.cassa_id FROM orders_cassa_names WHERE key = v_key;
            END IF;
        END IF;
    END IF;
    NEW.kassa := orders_cassa_main(NEW.cassa_id);
    RETURN NEW;
END $$;

UPDATE orders_cassa_names SET prefix = true WHERE key = 'favorit';
