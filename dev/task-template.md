@dev/prefix/writer.md
@dev/prefix/code.md

# Task: <short-name> (<YYYY-MM-DD>)

## Goal
<What must work after the task, 1-3 sentences.>

## Files
- autocash/modules/<name>/<PREFIX>_<file>.py
- autocash/modules/<name>/<PREFIX>_tests/<PREFIX>_test_<topic>.py

## Steps
1. <Concrete change: function, behaviour, SQL.>
2. <...>

## Do not touch
- Other modules' code and tables; existing migrations (new migration = new file only).
- <Anything else specific.>

## Module rules
(General code rules are in dev/prefix/code.md. Here only what is specific to this module.)
- <Tables, contracts, pitfalls from dev/prefix/modules/<PREFIX>.md.>

## Tests
- autocash/modules/<name>/<PREFIX>_tests/<PREFIX>_test_<topic>.py

## Docs to update
(The Developer updates these in this task; the Architect only checks them.)
- autocash/modules/<name>/<PREFIX>_readme.md
- CHANGELOG.md («Не выпущено»), knowledge/decisions.md, knowledge/contracts.md — if affected
- dev/state.md

## Done when
- check.ps1 prints OK.
- <Observable result, e.g. a test that covers the new behaviour passes.>
