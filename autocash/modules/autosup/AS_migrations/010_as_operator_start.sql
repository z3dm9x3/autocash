-- AS: the operator's start of Autosup in a chat («Добрый день», D-AS-21): when; its appeals that stop go to logs.
ALTER TABLE as_openings ADD COLUMN operator_start timestamptz;
