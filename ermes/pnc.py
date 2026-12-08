"""Paging network controller: schedules calls onto one ERMES channel (ETS 300 133-4 clause 10).

build_subsequence() in protocol.py fits one message per receiver into its own
batch. The controller here runs like a network: it keeps a stream of message
codewords that flows through the message partitions of consecutive batches
(10.5, 10.6), so a message can be as long as the system allows, and it
places initial addresses in the receivers' batches as calls come up.

Calls it knows:
    individual(page)              one message, any length (continues across batches)
    long_message(page, ...)       the long-message procedure (10.4): sub-messages + link counter
    group_call(members, page)     common temporary address procedure (10.3)
    remote_programming(...)       over-the-air receiver parameters (10.7)
    retransmit_number(...)        "latest message number" check (5.5.1.2.3)

Use one Controller per channel, submit the same calls to each.
"""

from collections import deque
from dataclasses import dataclass, field

from . import bch, protocol as P

# A message must start within 12 s of the start of the batch that carried its
# initial address (10.8). Only start a call when the stream ahead of it is short
# enough to be sent well inside that: about 9 s of message partitions.
MAX_BACKLOG = 1500

REMOTE_AIN = P.REMOTE_AIN
REMOTE_F = P.REMOTE_F


@dataclass
class Part:
    """One addressed message: an initial address in `batch`, then `words` in the stream.

    initial_address None: no initial address (the message of a group call, which goes
    to receivers already listening). new_batch: wait for a later batch than the part
    before it (sub-messages of a long message each get their own initial address)."""

    initial_address: object
    batch: int
    words: list
    label: str = ""
    external: bool = False
    new_batch: bool = False


@dataclass
class Call:
    parts: list
    label: str = ""
    done: int = 0  # parts sent
    last_batch_index: int = -1
    first_ia_time: float = None

    @property
    def finished(self) -> bool:
        return self.done >= len(self.parts)


@dataclass
class Event:
    time: float  # seconds since the controller started
    text: str


# --- building calls --------------------------------------------------------------------

def individual(page: P.Page) -> Call:
    words = P.page_codewords(page)
    text = page.text if len(page.text) <= 40 else page.text[:37] + "..."
    return Call([Part(page.initial_address, page.batch, words, f"{text!r}, {len(words)} codewords", page.external)],
                f"{page.address:06X} #{page.number}")


def _split(category: str, codes: list, chars: int) -> list:
    """Cut a long message into parts of about `chars` characters; numeric and data
    parts that are not last must fill whole codewords (no filler allowed)."""
    if category == "numeric":
        chars = max(9, chars - chars % 9)  # 9 digits = 36 bits = 2 words
    elif category == "data":
        chars = max(18, chars - chars % 18)
    return [codes[i:i + chars] for i in range(0, len(codes), chars)] or [[]]


def long_message(page: P.Page, part_chars: int = 300) -> Call:
    """The long-message procedure (10.4): every part is a separately addressed
    message with the same number; AIF = category + link counter (bits still to come).

    Edition 2 (page.edition 2) marks the first part AIT 000 (110 with a character set), the
    others 001 (101). Edition 1 sends AIT 001 in every part with the same AIF (-4 ed.1
    6.5.1.2.1 p.18, 11.4 p.30)."""
    page.validate()
    if page.category == "tone":
        raise ValueError("a tone call has no text to split")
    codes = P.char_codes(page.category, page.text, page.charset)
    width = P.CHAR_BITS[page.category]
    pieces = _split(page.category, codes, part_chars)
    remaining = len(codes) * width
    if remaining >= 1 << 16:
        raise P.MessageTooLong("the link counter allows at most 65535 bits")
    ain = int(page.urgent) << 3 | page.alert
    parts = []
    for n, piece in enumerate(pieces):
        first, last = n == 0, n == len(pieces) - 1
        if page.charset is None:
            ait = P.AIT_LONG_FIRST if first and page.edition >= 2 else P.AIT_LONG_NEXT
            aif = P._bits(P.CATEGORIES[page.category], 2) + P._bits(remaining, 16)
        else:
            ait = P.AIT_LONG_FIRST_CHARSET if first else P.AIT_LONG_NEXT_CHARSET
            aif = (P._bits(P.CATEGORIES[page.category], 2) + P._bits(remaining, 16)
                   + P._bits(page.charset, 5) + [0, 0])
        head = P.header(page.address, page.number, page.external, 1, ait << 4 | ain)
        data = P.data_bits(page.category, piece, page.lsb_first_chars, final=last)
        words = P.encode_message(head, P.opid_bits(page.home) + aif, data)
        parts.append(Part(page.initial_address, page.batch, words, f"part {n + 1}/{len(pieces)}",
                          page.external, new_batch=not first))
        remaining -= len(piece) * width
    return Call(parts, f"{page.address:06X} #{page.number} long, {len(pieces)} parts")


def group_call(members, page: P.Page, ctap: int, channel: int = 1) -> Call:
    """Group call with a common temporary address (10.3).

    members: [(address, message number, home or None)]. Each member gets a short
    message (AIT = CTAP pointer) after its initial address; the text then goes once
    to CTA = eighteen ones + pointer, with message number 0. Members are taken in
    the order their batches come up on `channel`, so the call fits in 12 s."""
    if not 0 <= ctap <= 15:
        raise ValueError("CTAP must be 0..15")
    if not members:
        raise ValueError("a group call needs members")
    parts = []
    for address, number, home in sorted(members, key=lambda m: P.slot_of_batch(channel, m[0] & 0xF)):
        head = P.header(address, number, home is not None, 1, P.AIT_CTAP << 4 | ctap)
        parts.append(Part(address >> 4, address & 0xF, P.encode_message(head, P.opid_bits(home)),
                          f"{address:06X} #{number} -> CTAP {ctap}", home is not None))
    cta = P.GROUP_INITIAL_ADDRESS << 4 | ctap
    message = P.Page(cta, page.text, page.category, 0, page.urgent, page.alert, page.lsb_first_chars,
                     charset=page.charset, edition=page.edition)
    parts.append(Part(None, ctap, P.page_codewords(message), f"CTA {cta:06X}: {page.text!r}"))
    return Call(parts, f"group of {len(members)} via CTAP {ctap}")


def remote_aif(function: str, what: str, zone=0, country=0, operator=0, initial_address=0, paging_area=0,
               sm=0b11111, nl=0) -> list:
    """AIF of a remote programming message (Tables 13, 14)."""
    f = P._bits(REMOTE_F[function], 2)
    oid = P._bits(P.opid(zone, country, operator), 13)
    if what == "address":
        return f + oid + P._bits(initial_address, 18)
    if what == "paging_area":
        return f + oid + P._bits(paging_area, 6)
    if what == "operator":
        return f + oid
    if what in ("home_ss", "away_ss"):
        if not 0 <= nl <= 5:
            raise ValueError("HNL/ENL must be 0..5")
        return f + P._bits(sm, 5) + P._bits(nl, 3)
    raise ValueError(f"unknown remote programming item {what!r}")


def remote_programming(address: int, number: int, what: str, function: str = "add", home=None, **values) -> Call:
    """Over-the-air programming of receiver parameters (10.7). The receiver must
    support it; the basic RIC cannot be erased."""
    head = P.header(address, number, home is not None, 1, P.AIT_REMOTE << 4 | REMOTE_AIN[what])
    words = P.encode_message(head, P.opid_bits(home) + remote_aif(function, what, **values))
    return Call([Part(address >> 4, address & 0xF, words, f"remote {function} {what}", home is not None)],
                f"{address:06X} #{number} remote {function} {what}")


def retransmit_number(address: int, number: int, home=None) -> Call:
    """Tell the receiver the latest message number, so it can spot a missed call."""
    head = P.header(address, number, home is not None, 1, P.AIT_MISC << 4 | P.MISC_RETRANSMIT_NUMBER)
    return Call([Part(address >> 4, address & 0xF, P.encode_message(head, P.opid_bits(home)),
                      f"latest number {number}", home is not None)], f"{address:06X} latest #{number}")


# --- the controller ----------------------------------------------------------------------

@dataclass
class Controller:
    net: P.Network
    channel: int = 1
    calls: list = field(default_factory=list)
    stream: deque = field(default_factory=deque)
    events: list = field(default_factory=list)
    batch_index: int = 0  # batches built so far
    clock: float = 0.0  # seconds since start, at the start of the next batch

    def submit(self, call: Call):
        self.calls.append(call)

    @property
    def idle(self) -> bool:
        return not self.calls and not any(w != P.DELIMITER for w in self.stream)

    def pending(self, label: str) -> bool:
        return any(c.label == label for c in self.calls)

    def _log(self, text):
        self.events.append(Event(self.clock, text))

    def _start_parts(self, batch: int) -> tuple:
        """Parts to address in this batch: (initial addresses, external flag)."""
        addresses, external = [], False
        for call in list(self.calls):
            while not call.finished:
                part = call.parts[call.done]
                if part.initial_address is not None:
                    if part.batch != batch or (part.new_batch and call.last_batch_index == self.batch_index):
                        break
                    if len(self.stream) > MAX_BACKLOG or len(addresses) >= P.MAX_INITIAL_ADDRESSES:
                        break
                    addresses.append(part.initial_address)
                    external |= part.external
                    if call.first_ia_time is None:
                        call.first_ia_time = self.clock
                elif call.first_ia_time is not None and self.clock - call.first_ia_time > 11.5:
                    self._log(f"warning: {call.label}: message would start more than 12 s after the first "
                              "initial address; receivers may have stopped listening")
                self._queue_message(part.words)
                call.done += 1
                call.last_batch_index = self.batch_index
                self._log(f"batch {P.BATCH_LETTERS[batch]}: {part.label}")
            if call.finished:
                self.calls.remove(call)
                self._log(f"done: {call.label}")
        return addresses, external

    def _queue_message(self, words):
        """Append a message to the stream: delimiter before (unless the stream already
        ends with one) and after it (5.5.5: one delimiter between messages)."""
        if not self.stream or self.stream[-1] != P.DELIMITER:
            self.stream.append(P.DELIMITER)
        self.stream.extend(words)
        self.stream.append(P.DELIMITER)

    def build_batch(self, cycle: int, ssn: int, slot: int, local_time) -> list:
        batch = P.batch_in_slot(self.channel, slot)
        addresses, external = self._start_parts(batch)
        addresses.sort(reverse=True)  # 5.4: highest initial address first
        i = len(addresses)
        j = P.CODEBLOCK - (4 + i) % P.CODEBLOCK
        length = P.slot_length(slot)
        k = (length - P.BATCH_OVERHEAD - i - j) // P.CODEBLOCK

        net = self.net
        eti = net.eti | int(external)
        first, second = P.system_information(net, cycle, ssn, batch)
        first = first & ~0b10 | eti << 1
        ssi = P.supplementary_information(net, P.ssit_at(net, cycle, ssn, slot), local_time)
        head = [P.PREAMBLE, P.SYNC_WORD, bch.encode(first), bch.encode(second), bch.encode(ssi)]
        head += [bch.encode(a) for a in addresses] + [P.APT] * j

        room = k * P.CODEBLOCK
        message = [self.stream.popleft() for _ in range(min(room, len(self.stream)))]
        message += [P.DELIMITER] * (room - len(message))
        # A message cut at the end of this partition continues right after the next
        # address partition, with no delimiter (10.5). Idle stream: drop trailing delimiters.
        if all(w == P.DELIMITER for w in self.stream):
            self.stream.clear()

        bits = P.words_to_bits(head) + P.interleave(message)
        self.batch_index += 1
        self.clock += length * bch.CODEWORD_BITS / P.BIT_RATE
        return bits

    def build_subsequence(self, cycle: int, ssn: int, local_time) -> list:
        self.net.validate()
        bits = []
        for slot in range(P.BATCHES):
            bits += self.build_batch(cycle, ssn, slot, local_time)
        assert len(bits) == P.BITS_PER_SUBSEQUENCE
        return bits
