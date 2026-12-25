"""AS 1.5: the directories of the manifest read from PostgreSQL (AS_manifest.md, D-AS-28).

Categories, case types, steps, stages, transitions, triggers, answers and the dictionary (AS_dictionary.md) live
only in the database (migrations 001, 003, 004); the code holds no copy of them.
They are read at the start and by `reload()`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

NA = "N/A"  # the category and the case type before they are known
ANY = "*"  # a transition for any other result

MONEY = "MONEY"  # the pseudo-category «деньги не пришли»: deposit or withdrawal is asked (D-AS-39)


@dataclass(frozen=True, slots=True)
class Stage:
    code: str
    step: int
    case_type: str | None
    title: str
    action: str
    params: dict[str, Any]
    expect: str | None
    timeout_s: float | None
    wait_s: float | None


@dataclass(frozen=True, slots=True)
class Transition:
    next_stage: str | None
    close: str | None
    set_category: str | None
    set_case_type: str | None


@dataclass(frozen=True, slots=True)
class Trigger:
    category: str
    name: str
    pattern: re.Pattern[str] | None
    media: str | None
    unless: re.Pattern[str] | None
    case_type: str | None = None  # the trigger names the exact case type (HOW2DOP), not only the category

    def hit(self, text: str, media: str | None) -> bool:
        if self.media is not None:
            return media == self.media
        low = text.lower()
        return (self.pattern is not None and self.pattern.search(low) is not None
                and (self.unless is None or self.unless.search(low) is None))


@dataclass(slots=True)
class Directory:
    categories: dict[str, str] = field(default_factory=dict)
    case_types: dict[str, tuple[str, str, str]] = field(default_factory=dict)  # code -> (category, level, title)
    steps: dict[int, str] = field(default_factory=dict)
    stages: dict[str, Stage] = field(default_factory=dict)
    transitions: dict[tuple[str, str], Transition] = field(default_factory=dict)  # of every origin ('*')
    # of one origin only (the bot, D-BOT-6): (stage, result, origin) -> the transition; taken before the common ones
    own: dict[tuple[str, str, str], Transition] = field(default_factory=dict)
    triggers: list[Trigger] = field(default_factory=list)
    answers: dict[str, set[str]] = field(default_factory=dict)
    words: dict[str, str] = field(default_factory=dict)  # the dictionary: a normal word or phrase -> its meaning
    phrases: dict[str, list[str]] = field(default_factory=dict)  # the pools of phrases (RO - the hold)
    variants: dict[str, list[str]] = field(default_factory=dict)  # stage -> its other texts (D-AS-43)

    def transition(self, stage: str, result: str, origin: str = "pool") -> Transition | None:
        """The exact result of the origin, the exact common one, then «any other» of the origin, the common one."""
        return (self.own.get((stage, result, origin)) or self.transitions.get((stage, result))
                or self.own.get((stage, ANY, origin)) or self.transitions.get((stage, ANY)))

    def topic(self, messages: list[tuple[str, str | None]]) -> str:
        """The result of the sorting of messages (text, media): an exact case type named by its triggers when no
        other category is there (HOW2DOP); else the only category; else mixed / none."""
        cats: set[str] = set()
        cases: set[str] = set()
        for text, media in messages:
            cats |= self.categories_of(text, media)
            cases |= {t.case_type for t in self.triggers if t.case_type and t.hit(text, media)}
        if len(cases) == 1:
            case = next(iter(cases))
            if cats <= {self.case_types[case][0]}:
                return case
        if len(cats) > 1:
            cats.discard(MONEY)  # «деньги не пришли» with a deposit or a withdrawal named: that one (D-AS-39)
        if cats == {"DOP", "WW"}:
            return MONEY  # «не приходит ни деп, ни вывод»: «депозит или вывод?» (D-AS-41)
        if cats:
            return next(iter(cats)) if len(cats) == 1 else "mixed"
        # Nothing but «спасибо / ок / понял» (D-AS-36): the player thanks, there is no question.
        texts = [text for text, _ in messages if text]
        return "thanks" if texts and all(self.is_done(t) for t in texts) else "none"

    def is_done(self, text: str) -> bool:
        """An answer «nothing more»: the whole of it is an answer `done`, or every word of it is («ок спасибо»)."""
        done = self.answers.get("done", set())
        n = normal(text)
        return bool(n) and (n in done or all(w in done for w in n.split()))

    def categories_of(self, text: str, media: str | None) -> set[str]:
        """The categories in a message: the triggers, and the aliases of categories in the dictionary."""
        found = {t.category for t in self.triggers if not t.case_type and t.hit(text, media)}
        padded = f" {normal(text)} "
        found |= {norm for word, norm in self.words.items()
                  if norm in self.categories and f" {word} " in padded}
        return found

    def meaning(self, text: str) -> str | None:
        """The meaning of an answer by the dictionary: the whole text, else its longest first words
        («да, по ней, спасибо» -> YES; «нет, другой вопрос» -> NO); None - not in the dictionary."""
        words = normal(text).split()
        for k in range(len(words), 0, -1):
            norm = self.words.get(" ".join(words[:k]))
            if norm is not None and norm not in self.categories:
                return norm
        return None


    def is_yes(self, text: str) -> bool:
        """The whole answer is a «да» (D-AS-44): «да», «да есть вопрос»; not «да. насчёт другого пополнения»."""
        return self.words.get(normal(text)) == "YES"

    def is_no(self, text: str) -> bool:
        """An answer «nothing more» that starts with «нет» (D-AS-44): «нет», «пока нет, ожидаю зачисления»; not when
        the rest asks something (a «?», a category of a question, the word «вопрос»)."""
        words = normal(text).split()
        if words[:2] == ["пока", "нет"]:
            rest = words[2:]
        elif words and self.words.get(words[0]) == "NO" and words[0] != "не":
            rest = words[1:]
        else:
            return False
        tail = " ".join(rest)
        return "?" not in text and "вопрос" not in tail and not self.categories_of(tail, None)


def _rx(value: str | None) -> re.Pattern[str] | None:
    return re.compile(value) if value else None


async def load(db: Any) -> Directory:
    d = Directory()
    d.categories = {r["code"]: r["title"] for r in await db.fetch("SELECT code, title FROM as15_categories")}
    d.case_types = {r["code"]: (r["category"], r["level"], r["title"])
                    for r in await db.fetch("SELECT code, category, level, title FROM as15_case_types")}
    d.steps = {int(r["step"]): r["title"] for r in await db.fetch("SELECT step, title FROM as15_steps")}
    for r in await db.fetch("SELECT * FROM as15_stages"):
        params = r["params"] if isinstance(r["params"], dict) else json.loads(r["params"] or "{}")
        d.stages[r["code"]] = Stage(r["code"], int(r["step"]), r["case_type"], r["title"], r["action"], params,
                                    r["expect"], r["timeout_s"], r["wait_s"])
    for r in await db.fetch("SELECT * FROM as15_transitions"):
        move = Transition(r["next_stage"], r["close"], r["set_category"], r["set_case_type"])
        origin = r["origin"]
        if origin == ANY:
            d.transitions[(r["stage"], r["result"])] = move
        else:
            d.own[(r["stage"], r["result"], origin)] = move
    d.triggers = [Trigger(r["category"], r["name"], _rx(r["pattern"]), r["media"], _rx(r["unless"]), r["case_type"])
                  for r in await db.fetch("SELECT * FROM as15_triggers ORDER BY id")]
    for r in await db.fetch("SELECT kind, text FROM as15_answers"):
        d.answers.setdefault(r["kind"], set()).add(normal(r["text"]))
    d.words = {normal(r["word"]): r["norm"] for r in await db.fetch("SELECT word, norm FROM as15_words")}
    for r in await db.fetch("SELECT pool, text FROM as15_phrases ORDER BY pool, text"):
        d.phrases.setdefault(r["pool"], []).append(r["text"])
    for r in await db.fetch("SELECT stage, text FROM as15_variants ORDER BY stage, text"):
        d.variants.setdefault(r["stage"], []).append(r["text"])
    return d


_PUNCT = re.compile(r"[^\w\s👍+]")


def normal(text: str) -> str:
    """Lower case, «ё» as «е», no punctuation, single spaces: «Нет, спасибо!» -> «нет спасибо»."""
    return " ".join(_PUNCT.sub(" ", text.lower().replace("ё", "е")).split())
