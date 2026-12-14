-- The data contract of players for other modules (TZ-14, D-ARCH-1): read only these views.
CREATE OR REPLACE VIEW players_v_players AS SELECT * FROM players;
CREATE OR REPLACE VIEW players_v_links AS SELECT * FROM players_links;
CREATE OR REPLACE VIEW players_v_nodes AS SELECT * FROM players_nodes;
CREATE OR REPLACE VIEW players_v_names AS SELECT * FROM players_names;
