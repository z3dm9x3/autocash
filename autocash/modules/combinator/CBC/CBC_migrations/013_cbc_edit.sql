-- «Лист рассылок» with buttons and the links by emoji (D-CBC-20, 2026-12-23).
ALTER TABLE cbc.runs
    ADD COLUMN src_entities jsonb,   -- content: the entities as typed, before the links; NULL - made before this
    ADD COLUMN elinks       jsonb,   -- content: the links by emoji, [{"e": "👀", "url": "https://…"}]
    ADD COLUMN edit_req     jsonb;   -- content: the new picture, text, links and `author`; done by the next tick
