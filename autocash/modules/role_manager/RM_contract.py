"""RM: the contract for other modules (TZ-15, D-ARCH-4) - the only file of Role Manager another module imports.

`bare` (a chat id without -100), `SERVICE_USERS` (Telegram's own service accounts). Roles and rights: the Directory
of the core (`svc.runtime().directory`). Read: rm_v_users, rm_v_groups, rm_v_roles, rm_v_managers.
SQL: rm_register_user, rm_auto_role. `manager_codes` / `manager_code`: the code of a manager by any spelling (D-RM-32).
"""

from autocash.modules.role_manager.RM_ids import bare
from autocash.modules.role_manager.RM_managers import manager_code, manager_codes
from autocash.modules.role_manager.RM_module import SERVICE_USERS

__all__ = ["SERVICE_USERS", "bare", "manager_code", "manager_codes"]
