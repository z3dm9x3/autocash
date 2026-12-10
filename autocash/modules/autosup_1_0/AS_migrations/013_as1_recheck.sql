-- AS 1.0 (customer 2026-12-09, D-AS-43, appeals #197/#198): «не пришло» after the answer about the term of the order
-- is the same order checked again, not a new question; a credited deposit is answered, not handed to the operator.
INSERT INTO as1_transitions (stage, result, origin, next_stage, close, set_category, set_case_type) VALUES
  ('MORE',            'recheck_dop', '*', 'DOP-STATUS',      NULL, NULL, NULL),
  ('MORE',            'recheck_ww',  '*', 'WW-STATUS',       NULL, NULL, NULL),
  ('DOP<30-FACT',     'recheck_dop', '*', 'DOP-STATUS',      NULL, NULL, NULL),
  ('WW<48-FACT',      'recheck_ww',  '*', 'WW-STATUS',       NULL, NULL, NULL),
  ('DOP-STATUS',      'success',     '*', 'BS-DOP-CREDITED', NULL, NULL, NULL),
  ('BS-DOP-CREDITED', 'sent',        '*', 'MORE',            NULL, NULL, NULL)
ON CONFLICT (stage, result, origin) DO NOTHING;
