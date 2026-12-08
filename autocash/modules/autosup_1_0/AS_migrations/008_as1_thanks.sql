-- Autosup 1.0 (2026-12-08, D-AS-36, the live test): a new appeal of nothing but «спасибо / ок / понял» (the player
-- answers after the appeal was closed) is closed at once, without «Какой у вас вопрос?». The result `thanks` of the
-- sorting: no category and every message is an answer «done».
INSERT INTO as1_transitions (stage, result, next_stage, close, set_category, set_case_type) VALUES
    ('GREET', 'thanks', NULL, 'done', NULL, NULL),
    ('SORT',  'thanks', NULL, 'done', NULL, NULL);
