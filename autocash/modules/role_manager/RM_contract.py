"""RM: the contract for other modules (TZ-15, D-ARCH-4) - the only file of Role Manager another module imports.

`bare` (a chat id without -100), `SERVICE_USERS` (Telegram's own service accounts). Roles and rights: the Directory
of the core (`svc.runtime().directory`). Read: rm_v_users, rm_v_groups, rm_v_roles, rm_v_managers.
SQL: rm_register_user, rm_auto_role. The roles of the site (RM_site, D-RM-33): `load_site_roles`, `save_site_roles`.
`manager_codes` / `manager_code`: the code of a manager by any spelling (D-RM-32).
"""

from autocash.modules.role_manager.RM_ids import bare
from autocash.modules.role_manager.RM_managers import manager_code, manager_codes
from autocash.modules.role_manager.RM_module import SERVICE_USERS
from autocash.modules.role_manager.RM_site import BASIC, CONTENT, MANAGER, PendingError, level
from autocash.modules.role_manager.RM_site import FILE as SITE_ROLES_FILE
from autocash.modules.role_manager.RM_site import load as load_site_roles
from autocash.modules.role_manager.RM_site import save as save_site_roles

__all__ = ["BASIC", "CONTENT", "MANAGER", "SERVICE_USERS", "SITE_ROLES_FILE", "PendingError", "bare", "level",
           "load_site_roles", "manager_code", "manager_codes", "save_site_roles"]
