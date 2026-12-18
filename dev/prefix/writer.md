# Writer rules

- Do only the task in this CLAUDE.md. Nothing beyond it.
- Change only the files listed under Files and Docs to update (new files too). Updating Docs to update is part of the task.
- Never commit, push, switch, checkout or reset branches.
- Never write to Telegram, never connect real accounts, never touch the live DB (port 5434), `secrets` or `config/`.
- After edits run `powershell -NoProfile -ExecutionPolicy Bypass -File deploy\windows\check.ps1`. Fix failures of your own code yourself.
- If the task itself is wrong or impossible: stop, write the reason in REPORT.md.
- At the end write REPORT.md in the worktree root: Status (done / blocked), changed files, check.ps1 output. In chat: one line.
