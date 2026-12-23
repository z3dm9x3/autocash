-- RM (customer 2026-12-23, D-RM-34): a group `sup` of several kassas - `/grole <ID> sup mongi monetra blade`.
-- One group per kassa stays; `pos` - the order of the command, the board shows the kassas in it.
CREATE TABLE rm_sup_kassas (
    group_tg_id bigint NOT NULL,
    kassa       text   NOT NULL,
    pos         int    NOT NULL,
    PRIMARY KEY (group_tg_id, pos)
);
CREATE UNIQUE INDEX rm_sup_kassas_kassa ON rm_sup_kassas (lower(kassa));
INSERT INTO rm_sup_kassas (group_tg_id, kassa, pos)
SELECT group_tg_id, sup_kassa, 1 FROM rm_groups WHERE sup_kassa IS NOT NULL;

-- The old column stays (rm_v_groups shows it) but is empty: the kassas are read from rm_v_sup_kassas.
UPDATE rm_groups SET sup_kassa = NULL WHERE sup_kassa IS NOT NULL;
COMMENT ON COLUMN rm_groups.sup_kassa IS 'not used since D-RM-34: see rm_sup_kassas';

CREATE VIEW rm_v_sup_kassas AS SELECT * FROM rm_sup_kassas;
