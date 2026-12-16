-- RM (customer, 2026-12-16, D-IF-1): the group role `info` - the group of Informator (IF) where a mailing to players
-- is made: the text once, then `/send_to_user <TGID>` as an answer to it for every player (or `/mailing` for all).
-- Read (policy full): the answers of the platform bot to our commands ("Пользователь с id … не найден") are stored
-- in `messages` and IF reads them for its report; no template sorts them, so no module takes them as cards.

INSERT INTO rm_roles (code, scope, title, policy, sort) VALUES ('info', 'group', 'Informator', 'full', 23)
ON CONFLICT (code) DO NOTHING;
