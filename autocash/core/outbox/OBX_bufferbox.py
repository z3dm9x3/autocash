"""OBX_Bufferbox: a forward through the group bufferbox (OBX_readme.md, D-OBX-10).

Account 1 must forward a message of the group X to the player A, but account 1 is not in X. Then, and only then:
  1. account 2 (in X and in bufferbox) forwards the message to bufferbox - the relay task;
  2. account 1 puts the reaction 🕊 on the copy in bufferbox ("taken");
  3. account 1 forwards the copy to A - the task itself, with its reply and its chain;
  4. after the delivery the copy is deleted from bufferbox - a task of the lowest priority.
A regular forward (account 1 is in X) never goes through bufferbox. bufferbox is a group with the role `bufferbox`
(Role Manager); with none, or no account 2, the forward goes as it would without it.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass

from autocash.core.config.loader import bare_group_id

ROLE = "bufferbox"


@dataclass(frozen=True, slots=True)
class Relay:
    buffer: int  # the chat id of bufferbox
    helpers: list[int]  # accounts in the group of the message and in bufferbox (account 2)


def buffers(chats: Iterable[int], group_role: Callable[[int], str | None]) -> list[int]:
    """The groups with the role bufferbox among `chats` (marked ids); `group_role` takes a bare id."""
    return sorted(c for c in chats if c < 0 and group_role(bare_group_id(c)) == ROLE)


def plan(account: int, src_chat: int, members: Callable[[int], Collection[int]],
         buffer_chats: Iterable[int]) -> Relay | None:
    """How `account` gets the message of `src_chat`: None when it is in that group itself (a regular forward) or
    when no bufferbox has both it and another account of that group."""
    if src_chat >= 0:
        return None
    src = members(src_chat)
    if account in src:
        return None
    for buffer in buffer_chats:
        inside = members(buffer)
        if account not in inside:
            continue
        helpers = [a for a in src if a in inside and a != account]
        if helpers:
            return Relay(buffer, helpers)
    return None


def reachable(account: int, src_chat: int, chats: dict[int, tuple[list[int], str | None]],
              group_role: Callable[[int], str | None]) -> bool:
    """A module's check (Services.chats(), the directory): can `account` forward a message of `src_chat` - itself or
    through bufferbox."""
    def members(chat: int) -> list[int]:
        return chats.get(chat, ([], None))[0]

    if account in members(src_chat):
        return True
    return plan(account, src_chat, members, buffers(chats, group_role)) is not None
