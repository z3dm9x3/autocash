# Writer rules

- Work in the live folder `C:\Users\user\remote-project\Autocash 1.1`, branch `dev`. The code you write there runs
  after the restart of Autocash.
- Do only the task in this CLAUDE.md. Nothing beyond it.
- Change only the files listed under Files and Docs to update (new files too). Updating Docs to update is part of the task.
- Someone else's uncommitted work in the folder (for example Cashcard) is not yours: do not edit, stage, stash or commit it.
- Git: commit your finished work into `dev` yourself, no separate permission in the task is needed: check that
  `git branch --show-current` prints `dev`, then `git add <your paths>` and `git commit`. Never commit into `writer`.
  A file that also has someone else's uncommitted edits: commit only your own hunks; if they cannot be separated,
  leave the file out and name it in REPORT.md. Never push, switch, checkout, reset, stash or merge --abort;
  the Architect pushes and restarts Autocash.
- Never write to Telegram, never connect real accounts, never touch the live DB (port 5434), `secrets` or `config/`.
- After edits run `powershell -NoProfile -ExecutionPolicy Bypass -File deploy\windows\check.ps1`. Fix failures of your own code yourself.
- If the task itself is wrong or impossible: stop, write the reason in REPORT.md.
- At the end write REPORT.md in the folder root: Status (done / blocked), changed files, check.ps1 output. In chat: one line.
