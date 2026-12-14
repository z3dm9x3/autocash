-- The data contract of Ticket System for other modules (TZ-14, D-ARCH-1). TZ-13 part 3 (TS keeps the appeals)
-- defines ts_v_appeals / ts_v_appeal_channels and redefines ts_v_tickets on the new tables.
CREATE OR REPLACE VIEW ts_v_tickets AS SELECT * FROM ts_tickets;
