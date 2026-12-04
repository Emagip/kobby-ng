"""ERMES air-interface framing (ETS 300 133-4, I1 version 02.01).

Time structure, all locked to UTC:
    sequence    = 60 minutes = 60 cycles (cycle number = minute of the hour)
    cycle       = 1 minute   = 5 subsequences (SSN 0..4)
    subsequence = 12 s       = 16 batches A..P = 2500 codewords = 75 000 bits
    batch       = PR, SYN, SI, SI, SSI, I x IA, J x APT, K x codeblock(9 codewords)

The first 15 time slots of a subsequence are 154 codewords long, the last
one is 190. On channel 1, slot n carries batch n; other channels are shifted
(Figure 3) so a scanning pager can step through channels without missing its batch.
"""

from dataclasses import dataclass
import datetime

from . import bch, charset


def _word(bits: str) -> int:
    return int(bits.replace(" ", ""), 2)


# Raw 30-bit words (sent without BCH coding).
PREAMBLE = _word("00 10 00 10 00 10 00 10 00 10 00 10 00 10 00")
SYNC_WORD = _word("10 00 10 10 00 10 00 00 10 10 00 00 10 10 10")
APT = _word("10 01 00 11 10 00 01 10 00 10 00 11 10 01 00")
DELIMITER = _word("11 01 01 01 11 10 01 11 11 10 11 10 11 10 11")

BIT_RATE = 6250
SYMBOL_RATE = 3125
SUBSEQUENCE_SECONDS = 12
SUBSEQUENCES_PER_CYCLE = 5
CODEWORDS_PER_SUBSEQUENCE = 2500
BITS_PER_SUBSEQUENCE = CODEWORDS_PER_SUBSEQUENCE * bch.CODEWORD_BITS
BATCHES = 16
SHORT_BATCH = 154
LONG_BATCH = 190
BATCH_OVERHEAD = 5  # PR, SYN, SI (2 codewords), SSI
CODEBLOCK = 9
MAX_INITIAL_ADDRESSES = 139

BATCH_LETTERS = "ABCDEFGHIJKLMNOP"

# Figure 3: order in which channels are shifted by one batch.
_CHANNEL_ORDER = (1, 3, 5, 7, 9, 11, 13, 15, 16, 14, 12, 10, 8, 6, 4, 2)
CHANNEL_SHIFT = {ch: i for i, ch in enumerate(_CHANNEL_ORDER)}

CATEGORIES = {"tone": 0, "numeric": 1, "alpha": 2, "data": 3}

# I1 version advertised in SSIT 0010 (main, sub).
IVR1 = (2, 1)


class MessageTooLong(ValueError):
    pass


def channel_frequency(channel: int) -> float:
    """Nominal carrier in Hz: fn = 169.400 MHz + n * 25 kHz, n = 1..16."""
    if channel not in CHANNEL_SHIFT:
        raise ValueError("ERMES channels are numbered 1..16")
    return 169.400e6 + channel * 25e3


def batch_in_slot(channel: int, slot: int) -> int:
    return (slot - CHANNEL_SHIFT[channel]) % BATCHES


def slot_of_batch(channel: int, batch: int) -> int:
    return (batch + CHANNEL_SHIFT[channel]) % BATCHES


def slot_length(slot: int) -> int:
    return LONG_BATCH if slot == BATCHES - 1 else SHORT_BATCH


def slot_offset_seconds(slot: int) -> float:
    return slot * SHORT_BATCH * bch.CODEWORD_BITS / BIT_RATE


@dataclass
class Network:
    """What the network broadcasts in every batch's system information."""

    zone: int = 2  # E.212 zone digit; France (MCC 208) is zone 2
    country: int = 8  # last two E.212 digits; France is 08
    operator: int = 0  # 3 bits, up to 8 operators per country
    paging_area: int = 0  # 6 bits
    fsi: int = 30  # frequency subset indicator; 30 = single-channel network, every FSN
    eti: int = 0  # external traffic indicator
    bai: int = 0  # border area indicator
    ivr1: tuple = IVR1
    # 'spec': SSIT steps through all 13 values batch by batch (5.3.2.1).
    # 'time': only zone/hour/date (0) and day/month/year (1), alternating per subsequence,
    #         so every batch gets the zone code every 24 s (helps early I1 01.xx pagers).
    ssi_mode: str = "spec"

    def validate(self):
        if self.ssi_mode not in ("spec", "time"):
            raise ValueError("ssi_mode must be 'spec' or 'time'")
        checks = (("zone", 7), ("country", 127), ("operator", 7), ("paging_area", 63), ("fsi", 31), ("eti", 1), ("bai", 1))
        for name, top in checks:
            value = getattr(self, name)
            if not 0 <= value <= top:
                raise ValueError(f"{name}={value} out of range 0..{top}")

    @property
    def opid(self) -> int:
        return self.zone << 10 | self.country << 3 | self.operator


@dataclass
class Page:
    """One message to one receiver, addressed by its 22-bit local address."""

    address: int
    text: str = ""
    category: str = "alpha"
    number: int = 1  # 1..31; 0 is the dummy number for group calls / numbering off
    urgent: bool = False
    alert: int = 0  # alert type 0..7
    lsb_first_chars: bool = False  # bit order of each character (spec: MSB first)

    def validate(self):
        if not 0 <= self.address < 1 << 22:
            raise ValueError("local address must fit in 22 bits")
        if self.category not in CATEGORIES:
            raise ValueError(f"category must be one of {sorted(CATEGORIES)}")
        if not 0 <= self.number <= 31:
            raise ValueError("message number must be 0..31")
        if not 0 <= self.alert <= 7:
            raise ValueError("alert type must be 0..7")

    @property
    def initial_address(self) -> int:
        return self.address >> 4

    @property
    def batch(self) -> int:
        return self.address & 0xF


# --- system information -----------------------------------------------------------

def system_information(net: Network, cycle: int, ssn: int, batch: int) -> tuple:
    """The two 18-bit SI words (Figure 5)."""
    first = net.country << 11 | net.operator << 8 | net.paging_area << 2 | net.eti << 1 | net.bai
    second = net.fsi << 13 | cycle << 7 | ssn << 4 | batch
    return first, second


def ssit_for(cycle: int, ssn: int, slot: int) -> int:
    """SSIT cycles through its 13 values, one step per transmitted batch (5.3.2.1)."""
    return (cycle * SUBSEQUENCES_PER_CYCLE * BATCHES + ssn * BATCHES + slot) % 13


def supplementary_information(net: Network, ssit: int, local: datetime.datetime) -> int:
    """The 18-bit SSI word: SSIT (4 bits) + SSIF (14 bits)."""
    if ssit == 0:  # zone / hour / date
        field = net.zone << 11 | local.hour << 6 | local.day << 1
    elif ssit == 1:  # day of week / month / year
        field = local.isoweekday() << 11 | local.month << 7 | (local.year - 1990) & 0x7F
    elif ssit == 2:  # I1 version of the network
        field = net.ivr1[0] << 7 | net.ivr1[1]
    else:  # reserved for future definition: default zero
        field = 0
    return ssit << 14 | field


# --- messages ----------------------------------------------------------------------

def _bits(value: int, width: int) -> list:
    return [value >> (width - 1 - i) & 1 for i in range(width)]


def _char_bits(code: int, width: int, lsb_first: bool) -> list:
    bits = _bits(code, width)
    return bits[::-1] if lsb_first else bits


def message_header(page: Page) -> int:
    """36-bit fixed header (Figure 10) for an individual call without additional info."""
    vif = CATEGORIES[page.category] << 4 | int(page.urgent) << 3 | page.alert
    return page.address << 14 | page.number << 9 | 0 << 8 | 0 << 7 | vif


def message_data_bits(page: Page) -> list:
    """Message characters, terminated and padded to a whole number of 18-bit words."""
    if page.category == "tone":
        return []
    if page.category == "alpha":
        bits = []
        for code in charset.encode_alpha(page.text):
            bits += _char_bits(code, 7, page.lsb_first_chars)
        filler = _char_bits(charset.EOM, 7, page.lsb_first_chars)
        bits += filler
    elif page.category == "numeric":
        bits = []
        for code in charset.encode_numeric(page.text):
            bits += _bits(code, 4)
        if not bits:
            return []
        filler = _bits(charset.NUMERIC_SPACE, 4)
    else:  # transparent data: text is a string of '0'/'1'
        bits = [int(b) for b in page.text if b in "01"] + [1]
        filler = [0]
    while len(bits) % bch.INFO_BITS:
        bits += filler[: bch.INFO_BITS - len(bits) % bch.INFO_BITS]
    return bits


def page_codewords(page: Page) -> list:
    """BCH-coded header + data codewords of one message (delimiters not included)."""
    page.validate()
    header = message_header(page)
    words = [bch.encode(header >> 18), bch.encode(header & bch.INFO_MASK)]
    data = message_data_bits(page)
    for i in range(0, len(data), bch.INFO_BITS):
        chunk = 0
        for bit in data[i : i + bch.INFO_BITS]:
            chunk = chunk << 1 | bit
        words.append(bch.encode(chunk))
    return words


def max_message_codewords(slot: int, initial_addresses: int = 1) -> int:
    """Room for header + data of a single message in one batch."""
    i = initial_addresses
    j = CODEBLOCK - (4 + i) % CODEBLOCK
    k = (slot_length(slot) - BATCH_OVERHEAD - i - j) // CODEBLOCK
    return k * CODEBLOCK - 2  # leading and trailing delimiter


# --- batch and subsequence assembly -----------------------------------------------

def words_to_bits(words) -> list:
    out = []
    for w in words:
        out += _bits(w, bch.CODEWORD_BITS)
    return out


def interleave(words) -> list:
    """Codeword interleaving to depth 9 (clause 7): send column by column."""
    if len(words) % CODEBLOCK:
        raise ValueError("message partition must be whole codeblocks")
    out = []
    for start in range(0, len(words), CODEBLOCK):
        block = words[start : start + CODEBLOCK]
        for bit in range(bch.CODEWORD_BITS - 1, -1, -1):
            out += [w >> bit & 1 for w in block]
    return out


def build_batch(net: Network, cycle: int, ssn: int, slot: int, channel: int, pages, local_time) -> list:
    """Return the bits of one batch time slot."""
    batch = batch_in_slot(channel, slot)
    pages = sorted(pages, key=lambda p: p.initial_address, reverse=True)
    for p in pages:
        if p.batch != batch:
            raise ValueError(f"page for batch {BATCH_LETTERS[p.batch]} placed in batch {BATCH_LETTERS[batch]}")
    i = len(pages)
    if i > MAX_INITIAL_ADDRESSES:
        raise ValueError("too many initial addresses for one batch")
    j = CODEBLOCK - (4 + i) % CODEBLOCK
    length = slot_length(slot)
    k = (length - BATCH_OVERHEAD - i - j) // CODEBLOCK

    si1, si2 = system_information(net, cycle, ssn, batch)
    if net.ssi_mode == "time":
        ssit = (cycle * SUBSEQUENCES_PER_CYCLE + ssn) % 2
    else:
        ssit = ssit_for(cycle, ssn, slot)
    ssi = supplementary_information(net, ssit, local_time)
    head = [PREAMBLE, SYNC_WORD, bch.encode(si1), bch.encode(si2), bch.encode(ssi)]
    head += [bch.encode(p.initial_address) for p in pages]
    head += [APT] * j

    message = []
    if pages:
        message.append(DELIMITER)
        for p in pages:
            message += page_codewords(p)
            message.append(DELIMITER)
    if len(message) > k * CODEBLOCK:
        raise MessageTooLong(
            f"batch {BATCH_LETTERS[batch]} needs {len(message)} message codewords, room for {k * CODEBLOCK}"
        )
    message += [DELIMITER] * (k * CODEBLOCK - len(message))

    bits = words_to_bits(head) + interleave(message)
    assert len(bits) == length * bch.CODEWORD_BITS
    return bits


def build_subsequence(net: Network, cycle: int, ssn: int, channel: int = 1, pages=(), local_time=None) -> list:
    """Return the 75 000 bits of one 12-second subsequence."""
    net.validate()
    if not 0 <= cycle <= 59 or not 0 <= ssn <= 4:
        raise ValueError("cycle must be 0..59 and SSN 0..4")
    if local_time is None:
        local_time = datetime.datetime.now()
    by_batch = {}
    for p in pages:
        by_batch.setdefault(p.batch, []).append(p)
    bits = []
    for slot in range(BATCHES):
        batch = batch_in_slot(channel, slot)
        bits += build_batch(net, cycle, ssn, slot, channel, by_batch.get(batch, []), local_time)
    assert len(bits) == BITS_PER_SUBSEQUENCE
    return bits


# --- timing ------------------------------------------------------------------------

def subsequence_at(epoch: float) -> tuple:
    """(cycle, ssn, start_epoch) of the subsequence that contains a UTC epoch time."""
    start = int(epoch // SUBSEQUENCE_SECONDS) * SUBSEQUENCE_SECONDS
    return (start // 60) % 60, (start % 60) // SUBSEQUENCE_SECONDS, start


def next_subsequence_start(epoch: float) -> int:
    return (int(epoch // SUBSEQUENCE_SECONDS) + 1) * SUBSEQUENCE_SECONDS
