"""Makes the login and a random password in the folder Send of the account Dmitry
(data/accounts/8201927395 .../Send/world_time_login.txt); the module Drop sends that folder to the Saved Messages of the
account, so the owner finds the login and the password there. Run from the project root; run again to change the
password:
    python -m autocash.web.kassa_site.make_credentials [login]
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys

from autocash import platform
from autocash.web.kassa_site.auth import CREDENTIALS_FILE, drop_dir


def main() -> None:
    login = sys.argv[1] if len(sys.argv) > 1 else "dmitry"
    folder = drop_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / CREDENTIALS_FILE
    path.write_text(f"login:    {login}\npassword: {secrets.token_urlsafe(18)}\n", "utf-8")
    if platform.NAME == "windows":  # only the current user may read it
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{os.environ['USERNAME']}:F"],
                       check=False, capture_output=True)
    print(f"Written: {path} (login {login}). The password is in that file.")


if __name__ == "__main__":
    main()
