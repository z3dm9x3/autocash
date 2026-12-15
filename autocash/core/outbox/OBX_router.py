"""OBX_Router: which account sends a task that is not bound to an account (D-OBX-3).

A task is BOUND when only one account may send it: a private dialog (the account the user wrote
to) or an account the module named. A bound task is not routed. An unbound task (a group, a
notification) goes to the account, among those that may write to the recipient, with the fewest
writes in the last minute plus tasks in its queue; on a tie, the account the scheduler gave the
sending duty for this chat (duties spread the chats over the accounts), then the one that wrote
longest ago.
Example: A sent 3, B 2, C 9 in the last minute -> B.

The decision is stored with the task: whether the router worked and the load of every candidate.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from autocash.core.outbox.OBX_antiflood import Antiflood


@dataclass(slots=True)
class Decision:
    account_id: int
    routed: bool  # True: chosen by the router among several accounts
    load: dict[int, int] = field(default_factory=dict)  # candidate -> writes last minute + queued


def choose_reader(candidates: list[int], antiflood: Antiflood, duty: int | None = None) -> int | None:
    """Reads: the account with the fewest reads in the last minute; on a tie the read duty of the chat."""
    if not candidates:
        return None
    return min(candidates, key=lambda a: (antiflood.recent_reads(a), a != duty, a))


def choose(candidates: list[int], antiflood: Antiflood, queued: Callable[[int], int],
           preferred: int | None = None, *, share: Callable[[int], float] | None = None,
           limit: Callable[[int], int] | None = None, rank: Callable[[int], int] | None = None,
           skip: set[int] | frozenset[int] = frozenset()) -> Decision | None:
    """The account for a task. Without `share`: the least loaded. With it (D-OBX-17): the accounts in `skip` (a
    reaction of theirs is on the message already) go last; by `rank` (a bot before a person), the first group with
    an account under its share (the load of the minute / its `limit`) gives the least loaded of them; nobody under -
    the least loaded against its share. A share is where an account tries to give a task away, not a refusal."""
    if not candidates:
        return None
    load = {a: antiflood.recent(a) + queued(a) for a in candidates}

    def order(a: int) -> tuple[int, bool, float, int]:
        return load[a], a != preferred, antiflood.last_write(a), a

    if share is None:
        return Decision(min(candidates, key=order), len(candidates) > 1, load)
    pool = [a for a in candidates if a not in skip] or list(candidates)
    lim = limit or (lambda a: 20)
    ratio = {a: load[a] / max(1, lim(a)) for a in pool}
    by_rank = rank or (lambda a: 0)
    for level in sorted({by_rank(a) for a in pool}):
        under = [a for a in pool if by_rank(a) == level and ratio[a] < share(a)]
        if under:
            return Decision(min(under, key=order), len(candidates) > 1, load)
    best = min(pool, key=lambda a: (ratio[a] / max(share(a), 0.01), by_rank(a), *order(a)))
    return Decision(best, len(candidates) > 1, load)
