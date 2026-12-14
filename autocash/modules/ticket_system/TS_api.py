"""TS: the name and the configuration of the module.

The appeals of Autosup 0.5 and their flow (receive, C-ticket, stages of TS) were removed with it (TZ-13 part 5,
D-AS-46); the store of the appeals is `TS_store` (D-TS-17). The configuration keeps its keys so that the existing
`ticket_system.config` still validates; `rules` and `code_exclusions` are read by Autosup 1.0 (TS_rules, TS_codes).
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from autocash.modules.ticket_system.TS_rules import DEFAULT_CODE_EXCLUSIONS, DEFAULT_RULES, RuleCfg

NAME = "ticket_system"


class TSConfig(BaseModel):
    burst_s: float = 15.0  # unused since TZ-13 (the C-ticket of 0.5)
    rules: list[RuleCfg] = Field(default_factory=lambda: [RuleCfg.model_validate(r) for r in DEFAULT_RULES])
    code_exclusions: list[str] = Field(default_factory=lambda: list(DEFAULT_CODE_EXCLUSIONS))  # never codes
    search_days: float = 7.0  # unused since TZ-13
    ca_stale_hours: float = 12.0  # unused since TZ-13
    reopen_hours: float = 24.0  # unused since TZ-13
