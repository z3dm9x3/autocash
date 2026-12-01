-- AS: the ID asked by the flow of a WW ticket (D-AS-9): the wait of the ID begins with the ticket, not with a
-- first or second contact.

ALTER TABLE as_dialogs DROP CONSTRAINT as_dialogs_contact_check;
ALTER TABLE as_dialogs ADD CONSTRAINT as_dialogs_contact_check CHECK (contact IN ('first', 'second', 'ticket'));
