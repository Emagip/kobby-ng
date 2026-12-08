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

from dataclasses import dataclass, field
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
CATEGORY_NAMES = {v: k for k, v in CATEGORIES.items()}

# Additional information types (AIT, 5.5.1.2): sent in the VIF when AII = 1.
AIT_LONG_FIRST = 0b000
AIT_LONG_NEXT = 0b001
AIT_REMOTE = 0b010
AIT_MISC = 0b100
AIT_LONG_NEXT_CHARSET = 0b101
AIT_LONG_FIRST_CHARSET = 0b110
AIT_CTAP = 0b111
MISC_RETRANSMIT_NUMBER = 0b0001
MISC_CHARSET = 0b0010

# Bits per character, and the most the system carries (ETS 300 133-2 4.2, -4 10.4).
CHAR_BITS = {"numeric": 4, "alpha": 7, "data": 1}
MAX_CHARS = {"numeric": 16000, "alpha": 9000, "data": 65535}
GROUP_INITIAL_ADDRESS = (1 << 18) - 1  # eighteen ones: CTA = this + 4-bit pointer

# Remote programming (5.5.1.2.2, Tables 12-14): AIN per item, and the 2-bit function F.
REMOTE_AIN = {"address": 0b0001, "paging_area": 0b0010, "operator": 0b0100, "home_ss": 0b1000, "away_ss": 0b0111}
REMOTE_F = {"add": 0b00, "remove": 0b01, "default": 0b10}

# I1 version of the 1997 edition, for SSIT 0010 (main, sub). Sent only when the network is given a version.
IVR1 = (2, 1)

# Editions of ETS 300 133-4: 1 (July 1992) and 2 (November 1997, I1 version 02.01). An edition 1 network is the
# default: older receivers (the NEC PA3E6-1A was tested on air) were built to it. What only edition 2 has:
#   - the long-message first part AIT 000, and AIT 110 / 101 with a character set (-4 Table 10 p.20);
#     edition 1 sends AIT 001 in every part with the same AIF (-4 ed.1 6.5.1.2.1 p.18);
#   - the 11-bit character set AIF of AIT 100 AIN 0010 (Fig.13 p.22); edition 1 has 5 bits there and no set
#     defined (ed.1 6.5.1.2.3 p.19). A NEC PA3E6-1A froze on the 11-bit form;
#   - message number 00000 on an individual call, "when the message numbering is deactivated" (Table 8
#     p.19); edition 1 keeps 00000 for group calls (ed.1 6.5.1 p.17);
#   - the SSIT cycle with type 0010, the network's I1 version (5.3.2.1 p.16).
EDITION_2_HINT = "an edition 2 feature (ETS 300 133-4, 1997): give the network a version (--network-version 2.1)"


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
    ivr1: tuple = None  # the network's I1 version (main, sub): None = an edition 1 network
    # 'time': only zone/hour/date (0) and day/month/year (1), alternating per subsequence, as real
    #         networks sent: every batch gets the zone code every 24 s.
    # 'spec': SSIT steps through all 13 values batch by batch (5.3.2.1), 0010 (the version) among
    #         them: edition 2 only.
    ssi_mode: str = "time"
    # Experiments: a custom SSIT rotation (one step per batch, like 'spec') used when
    # not empty, and fixed 14-bit fields that replace what an SSIT would carry.
    ssi_types: tuple = ()
    ssi_fields: dict = field(default_factory=dict)

    def validate(self):
        if self.ssi_mode not in ("spec", "time"):
            raise ValueError("ssi_mode must be 'spec' or 'time'")
        if any(not 0 <= t <= 15 for t in self.ssi_types):
            raise ValueError("SSIT values are 4 bits: 0..15")
        for t, value in self.ssi_fields.items():
            if not 0 <= t <= 15 or not 0 <= value < 1 << 14:
                raise ValueError(f"SSI field override {t}: {value} (SSIT 0..15, field 0..0x3FFF)")
        if self.ivr1 is not None:
            if len(self.ivr1) != 2 or not (0 <= self.ivr1[0] < 128 and 0 <= self.ivr1[1] < 128):
                raise ValueError("I1 version numbers are 7 bits: 0..127")
        elif self.ssi_mode == "spec" and not self.ssi_types:
            raise ValueError(f"SSI 'spec' (all 13 types, 0010 among them) is {EDITION_2_HINT}")
        elif 2 in self.ssi_types and 2 not in self.ssi_fields:
            raise ValueError(f"SSIT 0010 (the network version) is {EDITION_2_HINT}")
        checks = (("zone", 7), ("country", 127), ("operator", 7), ("paging_area", 63), ("fsi", 31), ("eti", 1), ("bai", 1))
        for name, top in checks:
            value = getattr(self, name)
            if not 0 <= value <= top:
                raise ValueError(f"{name}={value} out of range 0..{top}")

    @property
    def opid(self) -> int:
        return self.zone << 10 | self.country << 3 | self.operator

    @property
    def edition(self) -> int:
        return 1 if self.ivr1 is None else 2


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
    home: tuple = None  # (zone, country, operator) of a roaming receiver's home network: EB = 1 + OPID
    charset: int = None  # character set indicator (5.5.1.2.3, edition 2, alpha): None = basic set, no AIF
    edition: int = 1  # the network's edition: 2 allows the edition 2 forms (see EDITION_2_HINT)

    def validate(self):
        if not 0 <= self.address < 1 << 22:
            raise ValueError("local address must fit in 22 bits")
        if self.edition not in (1, 2):
            raise ValueError("edition must be 1 or 2")
        if self.home is not None:
            opid(*self.home)  # validates
        if self.charset is not None:
            if self.edition < 2:
                raise ValueError(f"a character set indication is {EDITION_2_HINT}")
            if self.category != "alpha":
                raise ValueError("a character set is for alphanumeric messages only (ETS 300 133-2 annex B)")
            if self.charset not in charset.TABLES:
                known = ", ".join(f"{c:05b}" for c in sorted(charset.TABLES))
                raise ValueError(f"character set {self.charset:05b}: no table for it here (known: {known})")
        if self.number == 0 and self.edition < 2 and self.address >> 4 != GROUP_INITIAL_ADDRESS:
            raise ValueError(f"message number 0 on an individual call (numbering deactivated) is {EDITION_2_HINT}; "
                             "edition 1 keeps 0 for group calls")
        limit = MAX_CHARS.get(self.category)
        if limit and len(self.text) > limit:
            raise MessageTooLong(f"{self.category} messages carry at most {limit} characters")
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

    @property
    def external(self) -> bool:
        return self.home is not None


NEC_PREFIX = "nec-"


def parse_address(text, group_ok: bool = False) -> int:
    """A receiver's 22-bit local address as people write it:
        0x318E40 / 3247680       the local address, hex (0x) or decimal
        nec-C63900               NEC's "TOKYO HEX": the local address x 4 in 6 hex digits, as NEC's
                                 programming software can show it (C63900 = 0x318E40, NEC's default)
    An initial address of eighteen ones (0x3FFFF0-0x3FFFFF) is the group initial address: with a
    CTAP pointer it makes a common temporary address (10.3), and a PAD uses it; nobody's own
    (refused unless group_ok)."""
    if isinstance(text, int) and not isinstance(text, bool):
        value = text
    else:
        s = str(text).strip()
        try:
            if s.lower().startswith(NEC_PREFIX):
                tokyo = int(s[len(NEC_PREFIX):], 16)
                if tokyo % 4 or not 0 <= tokyo <= 0xFFFFFC:
                    raise ValueError
                value = tokyo >> 2
            else:
                value = int(s, 0)
        except ValueError:
            raise ValueError(f"address {s!r}: a 22-bit local address (0x318E40 or 3247680) or NEC's TOKYO HEX, the "
                             "local address x 4 (nec-C63900)") from None
    if not 0 <= value < 1 << 22:
        raise ValueError(f"address {text}: a local address has 22 bits, 0..0x3FFFFF")
    if not group_ok and value >> 4 == GROUP_INITIAL_ADDRESS:
        raise ValueError(f"address 0x{value:06X}: initial address of eighteen ones, the group initial address "
                         "(10.3), not a receiver's")
    return value


def address_text(address: int) -> str:
    """'0x318E40 (NEC C63900), batch A'"""
    return f"0x{address:06X} (NEC {address << 2:06X}), batch {BATCH_LETTERS[address & 0xF]}"


def ric_bits(zone: int, country: int, operator: int, address: int) -> str:
    """The 35-bit radio identity code (3.1, Fig.1): zone 3, country 7, operator 3 | initial address 18, batch 4."""
    return f"{zone:03b} {country:07b} {operator:03b} {address >> 4:018b} {address & 0xF:04b}"


def opid(zone: int, country: int, operator: int) -> int:
    """13-bit operator identity: zone (3) + country (7) + operator (3)."""
    for name, value, top in (("zone", zone, 7), ("country", country, 127), ("operator", operator, 7)):
        if not 0 <= value <= top:
            raise ValueError(f"{name}={value} out of range 0..{top}")
    return zone << 10 | country << 3 | operator


# --- system information -----------------------------------------------------------

def system_information(net: Network, cycle: int, ssn: int, batch: int) -> tuple:
    """The two 18-bit SI words (Figure 5)."""
    first = net.country << 11 | net.operator << 8 | net.paging_area << 2 | net.eti << 1 | net.bai
    second = net.fsi << 13 | cycle << 7 | ssn << 4 | batch
    return first, second


def ssit_for(cycle: int, ssn: int, slot: int) -> int:
    """SSIT cycles through its 13 values, one step per transmitted batch (5.3.2.1)."""
    return (cycle * SUBSEQUENCES_PER_CYCLE * BATCHES + ssn * BATCHES + slot) % 13


def ssit_at(net: Network, cycle: int, ssn: int, slot: int) -> int:
    """The SSIT a network sends in a given batch slot."""
    if net.ssi_types:
        step = cycle * SUBSEQUENCES_PER_CYCLE * BATCHES + ssn * BATCHES + slot
        return net.ssi_types[step % len(net.ssi_types)]
    if net.ssi_mode == "time":
        return (cycle * SUBSEQUENCES_PER_CYCLE + ssn) % 2
    return ssit_for(cycle, ssn, slot)


def supplementary_information(net: Network, ssit: int, local: datetime.datetime) -> int:
    """The 18-bit SSI word: SSIT (4 bits) + SSIF (14 bits)."""
    if ssit in net.ssi_fields:
        ssif = net.ssi_fields[ssit]
    elif ssit == 0:  # zone / hour / date
        ssif = net.zone << 11 | local.hour << 6 | local.day << 1
    elif ssit == 1:  # day of week / month / year
        ssif = local.isoweekday() << 11 | local.month << 7 | (local.year - 1990) & 0x7F
    elif ssit == 2:  # I1 version of the network
        ssif = net.ivr1[0] << 7 | net.ivr1[1]
    else:  # reserved for future definition: default zero
        ssif = 0
    return ssit << 14 | ssif


# --- messages ----------------------------------------------------------------------

def _bits(value: int, width: int) -> list:
    return [value >> (width - 1 - i) & 1 for i in range(width)]


def _char_bits(code: int, width: int, lsb_first: bool) -> list:
    bits = _bits(code, width)
    return bits[::-1] if lsb_first else bits


def header(address: int, number: int, external: bool, aii: int, vif: int) -> int:
    """36-bit fixed message header (Figure 10)."""
    return address << 14 | number << 9 | int(external) << 8 | aii << 7 | vif


def normal_vif(category: str, urgent: bool, alert: int) -> int:
    """VIF for AII = 0 (Figure 11): RSVD, category, UMI, alert."""
    return CATEGORIES[category] << 4 | int(urgent) << 3 | alert


def message_header(page: Page) -> int:
    """36-bit fixed header for an individual call without additional information."""
    return header(page.address, page.number, page.external, 0, normal_vif(page.category, page.urgent, page.alert))


def char_codes(category: str, text: str, charset_indicator: int = None) -> list:
    """The message as a list of character codes (alpha 7 bit, numeric 4 bit, data 1 bit)."""
    if category == "alpha":
        return charset.encode_alpha(text, charset_indicator)
    if category == "numeric":
        return charset.encode_numeric(text)
    if category == "data":
        return [int(b) for b in text if b in "01"]
    return []


def data_bits(category: str, codes: list, lsb_first_chars: bool = False, final: bool = True) -> list:
    """Message data padded to whole 18-bit words (5.5.4).

    `final` is False for the first and middle parts of a long message: numeric and
    transparent data then get no filler, so those parts must fill whole codewords.
    Alphanumeric parts always end with EOM and EOM filler.
    """
    if category == "tone":
        return []
    width = CHAR_BITS[category]
    bits = []
    for code in codes:
        bits += _char_bits(code, width, lsb_first_chars) if category == "alpha" else _bits(code, width)
    if category == "alpha":
        filler = _char_bits(charset.EOM, 7, lsb_first_chars)
        bits += filler
    elif category == "numeric":
        if not bits:
            return []
        filler = _bits(charset.NUMERIC_SPACE, 4)
    else:
        if final:
            bits += [1]
        filler = [0]
    if not final and category != "alpha":
        if len(bits) % bch.INFO_BITS:
            raise ValueError("a non-final numeric/data part must fill whole codewords")
        return bits
    while len(bits) % bch.INFO_BITS:
        bits += filler[: bch.INFO_BITS - len(bits) % bch.INFO_BITS]
    return bits


def message_data_bits(page: Page) -> list:
    """Message characters, terminated and padded to a whole number of 18-bit words."""
    return data_bits(page.category, char_codes(page.category, page.text, page.charset), page.lsb_first_chars)


def encode_message(head: int, prefix: list = (), data: list = ()) -> list:
    """BCH codewords of one message: 36-bit header, then OPID/AIF bits (zero-padded to a
    codeword, 5.5.2), then the data bits (already a whole number of words)."""
    prefix = list(prefix)
    if prefix:
        prefix += [0] * (-len(prefix) % bch.INFO_BITS)
    payload = prefix + list(data)
    if len(payload) % bch.INFO_BITS:
        raise ValueError("message data must fill whole codewords")
    words = [bch.encode(head >> 18), bch.encode(head & bch.INFO_MASK)]
    for i in range(0, len(payload), bch.INFO_BITS):
        chunk = 0
        for bit in payload[i : i + bch.INFO_BITS]:
            chunk = chunk << 1 | bit
        words.append(bch.encode(chunk))
    return words


def opid_bits(home) -> list:
    return _bits(opid(*home), 13) if home is not None else []


def page_codewords(page: Page) -> list:
    """BCH-coded header + data codewords of one message (delimiters not included)."""
    page.validate()
    data = message_data_bits(page)
    if page.charset is None or page.category == "tone":
        return encode_message(message_header(page), opid_bits(page.home), data)
    # 5.5.1.2.3: AIT = miscellaneous, AIN = character set; AIF = UMI, alert, set, category
    aif = [int(page.urgent)] + _bits(page.alert, 3) + _bits(page.charset, 5) + _bits(CATEGORIES[page.category], 2)
    head = header(page.address, page.number, page.external, 1, AIT_MISC << 4 | MISC_CHARSET)
    return encode_message(head, opid_bits(page.home) + aif, data)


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
    ssi = supplementary_information(net, ssit_at(net, cycle, ssn, slot), local_time)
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
