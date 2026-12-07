"""Simulated traffic: message templates, background pages, and random pages to chosen receivers.

- **Background traffic** (`Traffic`): random pages to made-up receivers, so the channel looks like a busy network. A
  real network carried pages in every batch, all the time. Excluded receivers are never woken: no background page uses
  one of their initial addresses. The group-call address (initial address all ones) and initial address 0 are never
  used either.
- **Random pages to a receiver** (`Target`): pages to one chosen address at a set rate, as if people were paging it.
- **What they say** (`Templates`): lines like `Rappelle-moi au {phone}`, read from a text file (`templates.txt`).
"""

import datetime
import math
import os
import random
import re
from dataclasses import dataclass, field

from . import charset, protocol as P

DEFAULT_TEMPLATES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates.txt")
CATEGORIES = ("tone", "numeric", "alpha")
TEXT_CATEGORIES = ("alpha", "numeric")

NAMES = ["Julie", "Nicolas", "Sophie", "Thomas", "Isabelle", "Stephane", "Nathalie", "Christophe", "Sandrine",
         "Laurent", "Valerie", "Sebastien", "Celine", "Frederic", "Karine", "David", "Virginie", "Olivier",
         "Emilie", "Julien", "Aurelie", "Pierre", "Caroline", "Vincent", "Marie", "Jerome", "Claire", "Eric"]
DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]

PLACEHOLDERS = {
    "phone": "a French number, landline or mobile: 01 45 67 89 12",
    "mobile": "a mobile number: 06 12 34 56 78",
    "landline": "a landline number, 01 to 05",
    "time": "a time: 18h30; {time:.} gives 18.30",
    "now": "the time now: 18h04; {now:.} gives 18.04",
    "date": "a date in the next two weeks: 12/03; {date:.} gives 12.03",
    "day": "a day of the week: lundi",
    "name": "a first name",
    "num": "a whole number: {num:10-99} (default 1-99)",
    "digits": "random digits: {digits:4} (default 4)",
    "letter": "a capital letter",
    "pick": "one of the choices: {pick:oui|non|peut-etre}",
}
_TOKEN = re.compile(r"\{(\w+)(?::([^{}]*))?\}")


def _pairs(rng, count):
    return "".join(f" {rng.randrange(100):02d}" for _ in range(count))


def _fill(name: str, arg, rng: random.Random, now: datetime.datetime) -> str:
    if name == "phone":
        name = "mobile" if rng.random() < 0.4 else "landline"
    if name == "mobile":
        return f"0{rng.choice('67')}" + _pairs(rng, 4)
    if name == "landline":
        return f"0{rng.choice('1112345')}" + _pairs(rng, 4)
    if name == "time":
        return f"{rng.randrange(7, 23):02d}{arg if arg is not None else 'h'}{rng.randrange(0, 60, 5):02d}"
    if name == "now":
        return f"{now.hour:02d}{arg if arg is not None else 'h'}{now.minute:02d}"
    if name == "date":
        when = now + datetime.timedelta(days=rng.randrange(15))
        return f"{when.day:02d}{arg if arg is not None else '/'}{when.month:02d}"
    if name == "day":
        return rng.choice(DAYS)
    if name == "name":
        return rng.choice(NAMES)
    if name == "num":
        low, _, high = (arg or "1-99").partition("-")
        low, high = int(low), int(high or low)
        if high < low:
            raise ValueError(f"{{num:{arg}}}: give LOW-HIGH")
        return str(rng.randint(low, high))
    if name == "digits":
        count = int(arg or 4)
        if not 1 <= count <= 40:
            raise ValueError("{digits:N}: N is 1..40")
        return "".join(rng.choice("0123456789") for _ in range(count))
    if name == "letter":
        return rng.choice("ABCDEFGHJKLMNPRSTUVWXYZ")
    if name == "pick":
        choices = (arg or "").split("|")
        if not arg:
            raise ValueError("{pick:a|b|c}: give the choices")
        return rng.choice(choices)
    raise ValueError(f"unknown placeholder {{{name}}} (known: {', '.join(sorted(PLACEHOLDERS))})")


def expand(template: str, rng: random.Random, now: datetime.datetime = None) -> str:
    """Fill a template's placeholders. {{ and }} stand for literal braces."""
    now = now or datetime.datetime.now()
    parts = []
    for piece in re.split(r"(\{\{|\}\})", template):
        if piece in ("{{", "}}"):
            parts.append(piece[0])
            continue
        parts.append(_TOKEN.sub(lambda m: _fill(m.group(1), m.group(2), rng, now), piece))
    return "".join(parts)


@dataclass
class Templates:
    """Template lines per category, parsed from the text format of templates.txt."""

    lines: dict = field(default_factory=lambda: {c: [] for c in TEXT_CATEGORIES})
    text: str = ""

    @classmethod
    def parse(cls, text: str) -> "Templates":
        lines = {c: [] for c in TEXT_CATEGORIES}
        section = None
        for number, raw in enumerate(text.splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1].strip().lower()
                if section not in lines:
                    raise ValueError(f"line {number}: unknown section [{section}] (use [alpha] or [numeric])")
                continue
            if section is None:
                raise ValueError(f"line {number}: put templates under [alpha] or [numeric]")
            lines[section].append(line)
        templates = cls(lines, text)
        templates.check()
        return templates

    @classmethod
    def load(cls, path: str = DEFAULT_TEMPLATES) -> "Templates":
        with open(path, encoding="utf-8") as f:
            return cls.parse(f.read())

    def check(self, tries: int = 20):
        """Expand every template a few times and check the result fits its category."""
        if not any(self.lines.values()):
            raise ValueError("no templates: add lines under [alpha] or [numeric]")
        rng = random.Random(0)
        now = datetime.datetime(2026, 1, 1, 12, 0)
        for category, lines in self.lines.items():
            for line in lines:
                for _ in range(tries):
                    try:
                        text = expand(line, rng, now)
                        if category == "numeric":
                            charset.encode_numeric(text)
                    except ValueError as e:
                        raise ValueError(f"[{category}] {line!r}: {e}") from None
                    if len(text) > P.MAX_CHARS[category]:
                        raise ValueError(f"[{category}] {line!r}: longer than {P.MAX_CHARS[category]} characters")

    def has(self, category: str) -> bool:
        return category == "tone" or bool(self.lines.get(category))

    def message(self, category: str, rng: random.Random, now: datetime.datetime = None) -> str:
        if category == "tone":
            return ""
        return expand(rng.choice(self.lines[category]), rng, now)


def _mix(mix: dict) -> dict:
    if not mix or any(k not in CATEGORIES or v < 0 for k, v in mix.items()) or sum(mix.values()) <= 0:
        raise ValueError("mix: weights >= 0 for tone, numeric, alpha, not all zero")
    return mix


def _poisson(rng: random.Random, mean: float) -> int:
    """Poisson-distributed count (Knuth's method; the means here are small)."""
    if mean <= 0:
        return 0
    limit, product, count = math.exp(-mean), rng.random(), 0
    while product > limit:
        product *= rng.random()
        count += 1
    return count


def _category(rng: random.Random, mix: dict, templates: Templates) -> str:
    usable = {c: w for c, w in mix.items() if w > 0 and templates.has(c)}
    if not usable:
        raise ValueError("no templates for any category in the mix")
    categories, weights = zip(*usable.items())
    return rng.choices(categories, weights)[0]


@dataclass
class Traffic:
    """Background pages: so many per minute (Poisson), a share of each category, and receivers to leave alone."""

    rate: float = 6.0
    mix: dict = field(default_factory=lambda: {"tone": 1, "numeric": 3, "alpha": 4})
    exclude: set = field(default_factory=set)  # 22-bit local addresses
    urgent_share: float = 0.05
    seed: int = None
    templates: Templates = None

    MAX_RATE = 120.0

    def __post_init__(self):
        self.rng = random.Random(self.seed)
        self.numbers = {}
        if self.templates is None:
            self.templates = Templates.load()

    def validate(self):
        if not 0 <= self.rate <= self.MAX_RATE:
            raise ValueError(f"rate must be 0..{self.MAX_RATE:g} pages per minute")
        _mix(self.mix)
        if not 0 <= self.urgent_share <= 1:
            raise ValueError("urgent_share must be 0..1")

    def _address(self) -> int:
        avoid = {a >> 4 for a in self.exclude} | {0, P.GROUP_INITIAL_ADDRESS}
        while True:
            address = self.rng.randrange(1 << 22)
            if address >> 4 not in avoid:
                return address

    def page(self, now: datetime.datetime = None) -> P.Page:
        category = _category(self.rng, self.mix, self.templates)
        address = self._address()
        number = self.numbers.get(address, self.rng.randrange(31)) % 31 + 1
        self.numbers[address] = number
        if len(self.numbers) > 5000:
            self.numbers.clear()
        page = P.Page(address=address, text=self.templates.message(category, self.rng, now), category=category,
                      number=number, urgent=self.rng.random() < self.urgent_share,
                      alert=self.rng.randrange(8) if category == "tone" else 0)
        page.validate()
        return page

    def pages(self, seconds: float = P.SUBSEQUENCE_SECONDS, now: datetime.datetime = None) -> list:
        """The background pages for one stretch of time (default one subsequence)."""
        return [self.page(now) for _ in range(_poisson(self.rng, self.rate * seconds / 60))]


@dataclass
class Target:
    """Random pages to one receiver: so many per hour (Poisson), with a mix of categories.

    It only chooses when and what; the caller numbers the pages like any other, so the
    receiver files them as new messages."""

    address: int
    rate: float = 6.0  # pages per hour
    mix: dict = field(default_factory=lambda: {"tone": 0, "numeric": 1, "alpha": 3})
    urgent_share: float = 0.0
    enabled: bool = True

    MAX_RATE = 600.0

    def validate(self):
        if not 0 <= self.address <= 0x3FFFFF:
            raise ValueError("address: 22 bits, 0..0x3FFFFF")
        if not 0 <= self.rate <= self.MAX_RATE:
            raise ValueError(f"rate must be 0..{self.MAX_RATE:g} pages per hour")
        _mix(self.mix)
        if not 0 <= self.urgent_share <= 1:
            raise ValueError("urgent_share must be 0..1")

    def due(self, rng: random.Random, seconds: float = P.SUBSEQUENCE_SECONDS) -> int:
        """How many pages to send in this stretch of time."""
        return _poisson(rng, self.rate * seconds / 3600) if self.enabled else 0

    def message(self, rng: random.Random, templates: Templates, now: datetime.datetime = None) -> tuple:
        """(category, text, urgent) for one page."""
        category = _category(rng, self.mix, templates)
        return category, templates.message(category, rng, now), rng.random() < self.urgent_share

    def as_dict(self) -> dict:
        return {"address": f"{self.address:06X}", "rate": self.rate, "mix": self.mix,
                "urgent_share": self.urgent_share, "enabled": self.enabled}
