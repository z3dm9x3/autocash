"""CR: a PDF receipt of a transfer read into one normal form (customer 2026-12-11, D-CR-1).

PDFR gives the text and the metadata of the PDF; here the bank is told by its template (`CR_banks.yaml`) and every
field is read by the rules of the bank first, then by the common rules. Values are normalised: amounts are Decimal,
times are MSK (the banks write Moscow time; a time without a zone is taken as MSK), phones are +7XXXXXXXXXX.
The time the document was created is the metadata of the PDF (`/CreationDate`), else «Сформирована …» of the text.

`read(doc, file_name, templates)` -> Check, or CheckError with the answer for the person. A receipt is a text with
the amount and either the time of the transfer or the receiver; less than that is «данных чека нет».
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, Field, model_validator

from autocash.core import logcard
from autocash.modules.pdf_reader.PDFR_contract import PdfDocument

MSK = ZoneInfo("Europe/Moscow")
BANKS_FILE = Path(__file__).with_name("CR_banks.yaml")
NONE = "—"
FIELDS = ("transfer_at", "amount", "fee", "total", "sender_name", "sender_account", "sender_bank", "receiver_name",
          "receiver_phone", "receiver_card", "receiver_bank", "operation_id", "status", "created_text")


class CheckError(Exception):
    """The PDF is not a receipt, or its data can not be read; `text` is the answer for the person."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(code)
        self.code = code
        self.text = text


# ---- the templates (CR_banks.yaml) ------------------------------------------------------------------------------
class Rule(BaseModel):
    label: str | None = None
    before: str | None = None
    re: str | None = None
    value: str | None = None

    @model_validator(mode="after")
    def one_kind(self) -> Rule:
        if sum(x is not None for x in (self.label, self.before, self.re, self.value)) != 1:
            raise ValueError("a rule is exactly one of label / before / re / value")
        if self.re is not None:
            rx = re.compile(self.re)
            if not any(n == "v" or re.fullmatch(r"v\d+", n) for n in rx.groupindex):
                raise ValueError(f"the expression has no group (?P<v>…): {self.re}")
        return self


class Bank(BaseModel):
    id: str
    name: str
    detect: list[str] = Field(min_length=1)
    fields: dict[str, list[Rule]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def known_fields(self) -> Bank:
        _check_fields(self.fields)
        return self


class StatusWords(BaseModel):
    ok: list[str] = Field(default_factory=list)
    fail: list[str] = Field(default_factory=list)


class Templates(BaseModel):
    banks: list[Bank] = Field(default_factory=list)
    common: dict[str, list[Rule]] = Field(default_factory=dict)
    status: StatusWords = Field(default_factory=StatusWords)

    @model_validator(mode="after")
    def known_fields(self) -> Templates:
        _check_fields(self.common)
        return self

    def bank_of(self, text: str) -> Bank | None:
        for bank in self.banks:
            if all(re.search(rx, text, re.IGNORECASE) for rx in bank.detect):
                return bank
        return None


def _check_fields(fields: dict[str, list[Rule]]) -> None:
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise ValueError(f"unknown fields: {', '.join(sorted(unknown))}")


_cache: dict[Path, tuple[float, Templates]] = {}


def templates(path: Path = BANKS_FILE) -> Templates:
    """The templates of the file, read again when the file changes (tuning without a restart)."""
    mtime = path.stat().st_mtime
    hit = _cache.get(path)
    if hit is not None and hit[0] == mtime:
        return hit[1]
    loaded = Templates.model_validate(yaml.safe_load(path.read_text("utf-8")) or {})
    _cache[path] = (mtime, loaded)
    return loaded


# ---- the normal form -------------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Stamp:
    at: datetime  # aware, MSK
    seconds: bool  # the source gave the seconds

    def show(self) -> str:
        return self.at.astimezone(MSK).strftime("%d.%m.%Y %H:%M:%S" if self.seconds else "%d.%m.%Y %H:%M")


@dataclass(frozen=True, slots=True)
class Money:
    value: Decimal
    currency: str  # "₽" for roubles, else as the receipt writes it, or ""

    def show(self) -> str:
        whole, frac = divmod(abs(self.value), 1)
        text = f"{int(whole):,}".replace(",", " ")
        if frac:
            text += "," + f"{frac:.2f}"[2:]
        return ("-" if self.value < 0 else "") + text + (f" {self.currency}" if self.currency else "")


@dataclass(frozen=True, slots=True)
class Check:
    file_name: str | None
    bank: str | None  # the bank of the receipt by its template; None - not known
    transfer_at: Stamp | None
    amount: Money | None
    fee: Money | None
    total: Money | None
    sender_name: str | None
    sender_account: str | None
    sender_bank: str | None
    receiver_name: str | None
    receiver_phone: str | None
    receiver_card: str | None
    receiver_bank: str | None
    operation_id: str | None
    status: str | None  # as the receipt writes it; None - the receipt has none
    final: str | None  # "ok" / "fail" / None (no status, or a status of neither list)
    created_at: Stamp | None
    created_from: str  # "pdf" - the metadata; "text" - «Сформирована …»; "" - none


# ---- values ------------------------------------------------------------------------------------------------------
_SPACES = re.compile(r"[\s  ]+")
_MONEY = re.compile(r"(?<![\d.,])(-?\d{1,3}(?:[  ]\d{3})+|-?\d+)(?:[.,](\d{1,2}))?(?![\d])")
_RUB = re.compile(r"₽|\bRU[RB]\b|руб|\bр\.", re.IGNORECASE)
_CUR = re.compile(r"[^\d\s.,  ][^\d\s]*\s*$")
_MONTHS = ("январ", "феврал", "март", "апрел", "ма", "июн", "июл", "август", "сентябр", "октябр", "ноябр", "декабр")
_DT = (
    re.compile(r"(?P<d>\d{1,2})\.(?P<m>\d{1,2})\.(?P<y>\d{4})(?:\s*г\.?)?[,\s]+(?:в\s+)?"
               r"(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?"),
    re.compile(r"(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})[T\s]+(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?"),
    re.compile(r"(?P<d>\d{1,2})\s+(?P<w>январ|феврал|март|апрел|ма[йя]|июн|июл|август|сентябр|октябр|ноябр|декабр)"
               r"[а-я]*\s+(?P<y>\d{4})(?:\s*г\.?)?[,\s]+(?:в\s+)?(?P<H>\d{1,2}):(?P<M>\d{2})(?::(?P<S>\d{2}))?",
               re.IGNORECASE),
)


def money(text: str) -> Money | None:
    m = _MONEY.search(text)
    if m is None:
        return None
    try:
        value = Decimal(re.sub(r"[  ]", "", m.group(1)) + (f".{m.group(2)}" if m.group(2) else ""))
    except InvalidOperation:
        return None
    if not -100_000_000 < value < 100_000_000:
        return None
    rest = text[m.end():]
    if _RUB.search(text):
        currency = "₽"
    else:
        cur = _CUR.search(rest)
        currency = cur.group(0).strip() if cur else ""
    return Money(value, currency)


def stamp(text: str) -> Stamp | None:
    for rx in _DT:
        m = rx.search(text)
        if m is None:
            continue
        g = m.groupdict()
        month = (next(i for i, p in enumerate(_MONTHS, 1) if g["w"].lower().startswith(p)) if g.get("w")
                 else int(g["m"]))
        try:
            at = datetime(int(g["y"]), month, int(g["d"]), int(g["H"]), int(g["M"]), int(g["S"] or 0), tzinfo=MSK)
        except ValueError:
            continue
        return Stamp(at, g["S"] is not None)
    return None


def phone(text: str) -> str | None:
    digits = re.sub(r"\D", "", text)
    if len(digits) == 11 and digits[0] in "78":
        return "+7" + digits[1:]
    if len(digits) == 10 and digits[0] == "9":
        return "+7" + digits
    return "+" + digits if 11 <= len(digits) <= 15 and text.strip().startswith("+") else None


def plain(text: str) -> str | None:
    value = _SPACES.sub(" ", text).strip(" :;,")
    return value or None


def compact(text: str) -> str | None:
    value = re.sub(r"\s+", "", text)
    return value or None


KIND: dict[str, Callable[[str], Any]] = {
    "transfer_at": stamp, "created_text": stamp, "amount": money, "fee": money, "total": money,
    "receiver_phone": phone, "operation_id": compact,
}


# ---- the rules ---------------------------------------------------------------------------------------------------
def _norm(text: str) -> str:
    return text.casefold().replace("ё", "е")


def _lines(text: str) -> list[str]:
    return [_SPACES.sub(" ", line).strip() for line in text.splitlines()]


def _by_label(lines: list[str], label: str) -> str | None:
    want = _norm(label)
    for i, line in enumerate(lines):
        low = _norm(line)
        if not low.startswith(want):
            continue
        rest = line[len(want):]
        if rest[:1].isalnum():  # «Получатель» is not «Получателя»
            continue
        rest = rest.strip(" :")
        if rest:
            return rest
        return next((x for x in lines[i + 1:] if x), None)
    return None


def _before(lines: list[str], label: str) -> str | None:
    want = _norm(label)
    for i, line in enumerate(lines):
        low = _norm(line)
        if not low.endswith(want):
            continue
        head = line[: len(line) - len(want)].strip(" :")  # «19 500 ₽Сумма»: the value glued before the label
        if head:
            return head
        return next((x for x in reversed(lines[:i]) if x), None)
    return None


def _regex(text: str, expr: str) -> str | None:
    m = re.search(expr, text)
    if m is None:
        return None
    parts = sorted((n for n in m.groupdict() if n == "v" or re.fullmatch(r"v\d+", n)),
                   key=lambda n: 0 if n == "v" else int(n[1:]))
    return "".join(m.group(n) or "" for n in parts) or None


def _apply(rule: Rule, text: str, lines: list[str]) -> str | None:
    if rule.value is not None:
        return rule.value
    if rule.label is not None:
        return _by_label(lines, rule.label)
    if rule.before is not None:
        return _before(lines, rule.before)
    assert rule.re is not None
    return _regex(text, rule.re)


def field(name: str, rules: list[Rule], text: str, lines: list[str]) -> Any:
    """The first good value of the rules; None when none gives one."""
    kind = KIND.get(name, plain)
    for rule in rules:
        raw = _apply(rule, text, lines)
        if raw is None:
            continue
        value = kind(raw)
        if value is not None:
            return value
    return None


def final_of(status: str | None, words: StatusWords) -> str | None:
    if not status:
        return None
    low = _norm(status)
    if any(_norm(w) in low for w in words.fail):
        return "fail"
    if any(_norm(w) in low for w in words.ok):
        return "ok"
    return None


def _created(doc: PdfDocument) -> Stamp | None:
    if doc.created is None:
        return None
    at = doc.created if doc.created.tzinfo is not None else doc.created.replace(tzinfo=MSK)  # no zone: MSK
    return Stamp(at.astimezone(MSK), True)


# ---- the receipt -------------------------------------------------------------------------------------------------
def read(doc: PdfDocument, file_name: str | None, tpl: Templates) -> Check:
    text = doc.text
    if not text.strip():
        raise CheckError("no_text", "CR: в PDF нет текста (скан или картинка) — данных чека нет.")
    lines = _lines(text)
    bank = tpl.bank_of(text)
    values: dict[str, Any] = {}
    for name in FIELDS:
        rules = (bank.fields.get(name, []) if bank is not None else []) + tpl.common.get(name, [])
        values[name] = field(name, rules, text, lines)
    receiver = values["receiver_name"] or values["receiver_phone"] or values["receiver_card"]
    if values["amount"] is None or (values["transfer_at"] is None and receiver is None):
        raise CheckError("not_a_check", "CR: данных чека нет — в PDF не найдены сумма и дата перевода.")
    created = _created(doc)
    created_from = "pdf" if created is not None else ""
    if created is None and values["created_text"] is not None:
        created, created_from = values["created_text"], "text"
    return Check(
        file_name=file_name, bank=bank.name if bank is not None else None, transfer_at=values["transfer_at"],
        amount=values["amount"], fee=values["fee"], total=values["total"], sender_name=values["sender_name"],
        sender_account=values["sender_account"], sender_bank=values["sender_bank"],
        receiver_name=values["receiver_name"], receiver_phone=values["receiver_phone"],
        receiver_card=values["receiver_card"], receiver_bank=values["receiver_bank"],
        operation_id=values["operation_id"], status=values["status"],
        final=final_of(values["status"], tpl.status), created_at=created, created_from=created_from)


# ---- the answer --------------------------------------------------------------------------------------------------
def _party(name: str | None, requisite: str | None, bank: str | None) -> list[logcard.Part]:
    """«имя · реквизит · банк»: the requisite is monospace (to copy), a missing value is «—»."""
    req: logcard.Part = logcard.Code(requisite) if requisite else NONE
    return [name or NONE, " · ", req, " · ", bank or NONE]


def card(check: Check) -> logcard.Card:
    c = logcard.card("CR", f"🧾 Чек · {check.bank or 'банк не определён'}")
    c.row("файл", logcard.Code(check.file_name) if check.file_name else NONE)
    c.row("перевод", *([logcard.Code(check.transfer_at.show()), " МСК"] if check.transfer_at else [NONE]))
    amount: list[logcard.Part] = [logcard.Code(check.amount.show())] if check.amount else [NONE]
    if check.fee is not None:
        amount.append(f" · комиссия {check.fee.show()}")
    if check.total is not None:
        amount.append(f" · итого {check.total.show()}")
    c.row("сумма", *amount)
    c.row("отправитель", *_party(check.sender_name, check.sender_account, check.sender_bank))
    c.row("получатель", *_party(check.receiver_name, check.receiver_phone or check.receiver_card,
                                check.receiver_bank))
    c.row("операция СБП", logcard.Code(check.operation_id) if check.operation_id else NONE)
    final = ({"ok": "✅ ", "fail": "❌ "}.get(check.final or "", "") + check.status) if check.status else "не указана"
    c.row("финализация", final)
    created = NONE
    if check.created_at is not None:
        created = check.created_at.show() + " МСК" + (" (из текста)" if check.created_from == "text" else "")
    c.row("документ создан", created)
    return c
