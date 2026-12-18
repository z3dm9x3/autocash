@dev/prefix/writer.md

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
- Writes to Telegram only via `ctx.send` / `ctx.reply` (in `handle`) or `services.outbox`.
- Other modules' data: read `<owner>_v_*`, write owner's functions, import only `<PREFIX>_contract.py`.
- In `handle`: a write whose result is read goes in one `async with ctx.tx()`; otherwise `ctx.execute`.
- Messages/texts in Russian as given; do not invent message formats (fixtures: `tests/fixtures/messages/`).
- <Module-specific rules from dev/prefix/modules/<PREFIX>.md.>

## Tests
- autocash/modules/<name>/<PREFIX>_tests/<PREFIX>_test_<topic>.py

## Done when
- check.ps1 prints OK.
- <Observable result, e.g. a test that covers the new behaviour passes.>
