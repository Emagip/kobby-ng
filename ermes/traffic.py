"""Background traffic: random pages to made-up receivers, so the channel looks like a busy network.

A real network carried pages in every batch, all the time. A pager on a quiet channel only ever sees its own
messages; with traffic it also has to skip other receivers' initial addresses and messages, as it did in 1995.

Excluded receivers never get woken: no background page uses an initial address of theirs, so they never even
check a header. The group-call address (initial address all ones) and initial address 0 are never used.
"""

import random
from dataclasses import dataclass, field

from . import protocol as P

ALPHA_TEXTS = [
    "Rappelle-moi au bureau",
    "RDV 18h gare de Lyon",
    "Je suis en retard, 20 min",
    "Appelle maman",
    "OK pour ce soir",
    "Reunion annulee",
    "Ton colis est arrive",
    "On se retrouve au cafe",
    "Bon anniversaire !",
    "Rappeler M. Martin, urgent",
    "Code porte: 4512B",
    "Je t'attends en bas",
    "Match reporte a dimanche",
    "Pense au pain",
    "Bisous",
    "CAC40 1932.15 +0.8%",
    "Meteo Paris: 14C averses",
    "Trafic: bouchon A6 sens Paris",
    "Loto: 4 12 19 27 33 41 C:8",
    "PSG-OM 2-1",
]


def _numeric_text(rng: random.Random) -> str:
    kind = rng.random()
    if kind < 0.6:  # a phone number to call back
        return "0" + str(rng.choice([1, 1, 1, 6, 6, 3, 4, 5])) + "".join(
            f" {rng.randrange(100):02d}" for _ in range(4))
    if kind < 0.85:  # a short code
        return str(rng.randrange(10, 10000))
    return f"{rng.randrange(24):02d}.{rng.randrange(60):02d}"


@dataclass
class Traffic:
    """Pages per minute (Poisson), the share of each category, and receivers to leave alone."""

    rate: float = 6.0
    mix: dict = field(default_factory=lambda: {"tone": 1, "numeric": 3, "alpha": 4})
    exclude: set = field(default_factory=set)  # 22-bit local addresses
    urgent_share: float = 0.05
    seed: int = None

    MAX_RATE = 120.0

    def __post_init__(self):
        self.rng = random.Random(self.seed)
        self.numbers = {}

    def validate(self):
        if not 0 <= self.rate <= self.MAX_RATE:
            raise ValueError(f"rate must be 0..{self.MAX_RATE:g} pages per minute")
        if not self.mix or any(k not in ("tone", "numeric", "alpha") or v < 0 for k, v in self.mix.items()) \
                or sum(self.mix.values()) <= 0:
            raise ValueError("mix: weights >= 0 for tone, numeric, alpha, not all zero")
        if not 0 <= self.urgent_share <= 1:
            raise ValueError("urgent_share must be 0..1")

    def _address(self) -> int:
        avoid = {a >> 4 for a in self.exclude} | {0, P.GROUP_INITIAL_ADDRESS}
        while True:
            address = self.rng.randrange(1 << 22)
            if address >> 4 not in avoid:
                return address

    def _count(self, seconds: float) -> int:
        """Poisson-distributed count with mean rate * seconds / 60 (Knuth's method; the mean is small)."""
        mean = self.rate * seconds / 60
        if mean <= 0:
            return 0
        limit, product, count = pow(2.718281828459045, -mean), self.rng.random(), 0
        while product > limit:
            product *= self.rng.random()
            count += 1
        return count

    def page(self) -> P.Page:
        categories, weights = zip(*self.mix.items())
        category = self.rng.choices(categories, weights)[0]
        address = self._address()
        number = self.numbers.get(address, self.rng.randrange(31)) % 31 + 1
        self.numbers[address] = number
        if len(self.numbers) > 5000:
            self.numbers.clear()
        text = {"tone": "", "numeric": _numeric_text(self.rng), "alpha": self.rng.choice(ALPHA_TEXTS)}[category]
        page = P.Page(address=address, text=text, category=category, number=number,
                      urgent=self.rng.random() < self.urgent_share, alert=self.rng.randrange(8) if category == "tone" else 0)
        page.validate()
        return page

    def pages(self, seconds: float = P.SUBSEQUENCE_SECONDS) -> list:
        """The background pages for one stretch of time (default one subsequence)."""
        return [self.page() for _ in range(self._count(seconds))]
