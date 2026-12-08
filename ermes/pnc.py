"""Paging network controller: schedules calls onto one ERMES channel (ETS 300 133-4 clause 10).

build_subsequence() in protocol.py fits one message per receiver into its own
batch. The controller here runs like a network: it fills every batch from the
calls waiting, so a message can be as long as the system allows (it runs on into
the next batches, 10.5, 10.6), and it places initial addresses in the receivers'
batches as calls come up.

Filling a batch:
    1. the rest of a message that runs on from the batch before, first and without a
       delimiter before it (10.5);
    2. the entries of the group calls under way, the older call first: a member's
       initial address, its pointer in a later batch, the text after the last pointer;
    3. the other calls in the order they came. One that does not fit whole steps aside
       for the ones behind it and waits for its receiver's next batch;
    4. then one message that did not fit may run on into the next batches, if it is the
       highest local address of the batch (it has to be its last message).
The messages of a batch go in ascending order of local address: a receiver looking
for its message stops at a message to a higher address than its own (a NEC PA3E6-1A
missed its message behind a higher one, on air). A batch with messages but no
initial address gets a PAD, an initial address of eighteen ones (-5 7.1.2, Fig.4).

Calls it knows:
    individual(page)              one message, any length (runs on across batches)
    long_message(page, ...)       the long-message procedure (10.4): sub-messages + link counter
    group_call(members, page)     common temporary address procedure (10.3)
    remote_programming(...)       over-the-air receiver parameters (10.7)
    retransmit_number(...)        "latest message number" check (5.5.1.2.3)

Use one Controller per channel, submit the same calls to each.
"""

from dataclasses import dataclass, field

from . import bch, protocol as P

REMOTE_AIN = P.REMOTE_AIN
REMOTE_F = P.REMOTE_F

# 10.8.2 p.35: a receiver searches for its message for 12 s from the start of the batch
# with its initial address: a subsequence, 16 batches. A message for it must begin in one
# of the 15 batches after that batch; a CTAP is free again from the 16th batch after the
# last member's initial address.
SEARCH_BATCHES = 16
PAD = P.GROUP_INITIAL_ADDRESS  # eighteen ones: nobody's own initial address


@dataclass
class Part:
    """One addressed message: an initial address in `batch`, then `words` in the
    message partition.

    initial_address None: no initial address (the message of a group call, which goes
    to receivers already listening). new_batch: wait for a later batch than the part
    before it (sub-messages of a long message each get their own initial address)."""

    initial_address: object
    batch: int
    words: list
    label: str = ""
    external: bool = False
    new_batch: bool = False

    @property
    def address(self) -> int:
        """The 22-bit local address the message goes to (for the order in the batch)."""
        return (self.initial_address if self.initial_address is not None else P.GROUP_INITIAL_ADDRESS) << 4 | self.batch


@dataclass
class Group:
    """A group call: its members [(address, number, home)], the text's page, the CTAP asked
    for (None: the controller chooses one)."""

    members: list
    page: P.Page
    ctap: object = None


@dataclass
class Call:
    parts: list
    label: str = ""
    done: int = 0  # parts sent
    last_batch_index: int = -1
    group: Group = None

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


def group_call(members, page: P.Page, ctap: int = None, channel: int = 1) -> Call:
    """Group call with a common temporary address (10.3).

    members: [(address, message number, home or None)]. Each member is initially
    addressed in its own batch; in a later batch it gets a short message (AIT 111, AIN =
    the CTAP pointer); after the last pointer the text goes once to CTA = eighteen ones +
    pointer, with message number 0. The controller chooses a free CTAP (10.8.2) unless
    `ctap` asks for one, and builds the parts when the call starts. (`channel` is kept for
    callers of the earlier form; the controller's channel counts.)"""
    if ctap is not None and not 0 <= ctap <= 15:
        raise ValueError("CTAP must be 0..15")
    if not members:
        raise ValueError("a group call needs members")
    if len({m[0] for m in members}) != len(members):
        raise ValueError("a member is given twice")
    P.Page(P.GROUP_INITIAL_ADDRESS << 4, page.text, page.category, 0, page.urgent, page.alert,
           page.lsb_first_chars, charset=page.charset, edition=page.edition).validate()
    return Call([], f"group of {len(members)}", group=Group(list(members), page, ctap))


def _pointer_words(address, number, home, ctap) -> list:
    head = P.header(address, number, home is not None, 1, P.AIT_CTAP << 4 | ctap)
    return P.encode_message(head, P.opid_bits(home))


def _text_words(page: P.Page, ctap: int) -> list:
    message = P.Page(P.GROUP_INITIAL_ADDRESS << 4 | ctap, page.text, page.category, 0, page.urgent, page.alert,
                     page.lsb_first_chars, charset=page.charset, edition=page.edition)
    return P.page_codewords(message)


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

def message_room(slot: int, initial_addresses: int) -> int:
    """Codewords of the message partition of a batch with this many initial addresses."""
    i = initial_addresses
    j = P.CODEBLOCK - (4 + i) % P.CODEBLOCK
    return (P.slot_length(slot) - P.BATCH_OVERHEAD - i - j) // P.CODEBLOCK * P.CODEBLOCK


@dataclass
class _Member:
    address: int
    number: int
    home: object
    ia_at: int = None  # batch index of its initial address
    pointer_at: int = None  # batch index of its pointer


@dataclass
class _Running:
    """A group call under way on this channel, holding its CTAP."""

    call: Call
    ctap: int
    members: list
    text: list  # the text's codewords
    first_ia: int = None
    text_at: int = None  # batch index where the text commenced
    started_at: int = 0

    @property
    def last_ia(self):
        return max((m.ia_at for m in self.members if m.ia_at is not None), default=None)

    @property
    def open(self) -> bool:
        """Its entries are not all out yet: its members take no other message."""
        return self.text_at is None


@dataclass
class _Entry:
    """A candidate for this batch: an initial address and/or a message."""

    address: int  # local address (order in the batch)
    ia: object  # initial address to put in the address partition, or None
    words: list  # message codewords (closing delimiter not included); [] = initial address only
    label: str
    external: bool = False
    done: object = None  # called when it goes on air (with the batch index)


@dataclass
class Controller:
    net: P.Network
    channel: int = 1
    calls: list = field(default_factory=list)
    events: list = field(default_factory=list)
    batch_index: int = 0  # batches built so far
    clock: float = 0.0  # seconds since start, at the start of the next batch
    # -5 7.8 Fig.16: a member's pointer in the batch of its initial address. 10.3 has the
    # member search "in subsequent batches" (Fig.21: the pointers in later batches): default.
    group_same_batch: bool = False
    carry: list = field(default_factory=list)  # the rest of a message running on, its delimiter included
    carry_label: str = ""
    carry_address: int = -1  # the receiver of the message running on: no other message to it meanwhile
    groups: list = field(default_factory=list)  # _Running, oldest first
    ctaps: list = field(default_factory=lambda: [None] * 16)  # batch index from which each is free; None = free

    def submit(self, call: Call):
        self.calls.append(call)

    @property
    def idle(self) -> bool:
        return not self.calls and not self.groups and not any(w != P.DELIMITER for w in self.carry)

    def pending(self, label: str) -> bool:
        return any(c.label == label for c in self.calls) or any(g.call.label == label for g in self.groups)

    def _log(self, text):
        self.events.append(Event(self.clock, text))

    # --- group calls ---

    def _members_busy(self) -> set:
        return {m.address for g in self.groups if g.open for m in g.members}

    def _free_ctap(self, wanted):
        for c in ([wanted] if wanted is not None else range(16)):
            free_from = self.ctaps[c]
            if free_from is None or free_from <= self.batch_index:
                return c
        return None

    def _try_start(self, call: Call, slot: int) -> bool:
        """Start a group call now if its first member's batch is this one, the text can begin
        within 15 batches of that initial address (10.8.2), and a CTAP is free."""
        g = call.group
        offsets = sorted({(P.slot_of_batch(self.channel, a & 0xF) - slot) % P.BATCHES for a, _, _ in g.members})
        # the start: the member after the widest gap, so the members span the fewest batches
        gaps = [((offsets[(k + 1) % len(offsets)] - offsets[k]) % P.BATCHES or P.BATCHES, k) for k in range(len(offsets))]
        _, k = max(gaps)
        first = offsets[(k + 1) % len(offsets)]
        span = (offsets[k] - first) % P.BATCHES
        text_after = 1 if self.group_same_batch else 2  # the text after the last pointer, in a later batch
        if span + text_after >= SEARCH_BATCHES:
            self.calls.remove(call)
            self._log(f"dropped: {call.label}: its members' batches span {span + 1} batches; the text could not "
                      f"begin within 15 batches of the first initial address (10.8.2): send it as two calls")
            return False
        if first != 0:
            return False
        if any(w != P.DELIMITER for w in self.carry) and len(self.carry) >= message_room(slot, 0):
            return False  # a message running on fills this batch: start when it ends
        members = {a for a, _, _ in g.members}
        if self._members_busy() & members:
            return False  # its members are in another call (one call per receiver at a time)
        earlier = self.calls[:self.calls.index(call)]
        if any((c.group and members & {a for a, _, _ in c.group.members})
               or (not c.group and c.parts[c.done].address in members) for c in earlier if not c.finished):
            return False  # a call to a member came before it: that one first (its number is lower)
        if any(w != P.DELIMITER for w in self.carry) and self.carry_address in members:
            return False  # a message to a member is running on
        ctap = self._free_ctap(g.ctap)
        if ctap is None:
            return False
        self.calls.remove(call)
        self.ctaps[ctap] = float("inf")  # held until the call is over
        running = _Running(call, ctap, [_Member(a, n, h) for a, n, h in g.members], _text_words(g.page, ctap),
                           started_at=self.batch_index)
        self.groups.append(running)
        self._log(f"start: {call.label}, CTAP {ctap}")
        return True

    def _group_entries(self, batch: int) -> list:
        out = []
        for g in self.groups:
            for m in g.members:
                if m.ia_at is None:
                    if m.address & 0xF != batch:
                        continue
                    words = []
                    if self.group_same_batch:
                        words = _pointer_words(m.address, m.number, m.home, g.ctap)

                    def ia_done(index, m=m, g=g):
                        m.ia_at = index
                        g.first_ia = index if g.first_ia is None else g.first_ia
                        if self.group_same_batch:
                            m.pointer_at = index

                    out.append(_Entry(m.address, m.address >> 4, words,
                                      f"{m.address:06X} #{m.number} initial address" + (f", -> CTAP {g.ctap}" if words else ""),
                                      m.home is not None, ia_done))
                elif m.pointer_at is None and m.ia_at < self.batch_index:
                    if self.batch_index - m.ia_at >= SEARCH_BATCHES:
                        self._log(f"warning: CTAP {g.ctap}: the pointer to {m.address:06X} after its search (10.8.2)")

                    def ptr_done(index, m=m):
                        m.pointer_at = index

                    out.append(_Entry(m.address, None, _pointer_words(m.address, m.number, m.home, g.ctap),
                                      f"{m.address:06X} #{m.number} -> CTAP {g.ctap}", m.home is not None, ptr_done))
            last_ptr = max((m.pointer_at for m in g.members), default=None) if all(m.pointer_at is not None for m in g.members) else None
            if g.text_at is None and last_ptr is not None and last_ptr < self.batch_index:
                if self.batch_index - g.first_ia >= SEARCH_BATCHES:
                    self._log(f"warning: CTAP {g.ctap}: the text {self.batch_index - g.first_ia} batches after the "
                              "first initial address: the members have stopped searching (10.8.2)")

                def text_done(index, g=g):
                    g.text_at = index

                cta = P.GROUP_INITIAL_ADDRESS << 4 | g.ctap
                out.append(_Entry(cta, None, g.text, f"CTA {cta:06X}: {g.call.group.page.text!r}", False, text_done))
        return out

    def _groups_update(self):
        for g in list(self.groups):
            last = g.last_ia
            if g.text_at is not None and last is not None and self.batch_index - last >= SEARCH_BATCHES:
                self.ctaps[g.ctap] = self.batch_index  # free from this batch on
                self.groups.remove(g)
                self._log(f"done: {g.call.label} (CTAP {g.ctap} free)")

    # --- individual calls ---

    def _call_entries(self, batch: int, busy: set) -> list:
        """The next part of each call whose receiver's batch this is. Calls to one receiver go
        in the order they came (their message numbers were given in that order): several in
        one batch in that order, none after one that can't go in this batch, none while a
        group call to it waits ahead (build_batch: none after one that does not fit)."""
        out, blocked = [], set()
        for call in self.calls:
            if call.finished:
                continue
            if call.group is not None:
                blocked |= {a for a, _, _ in call.group.members}
                continue
            part = call.parts[call.done]
            if part.address in blocked:
                continue
            if (part.batch != batch or (part.new_batch and call.last_batch_index == self.batch_index)
                    or part.address in busy):
                blocked.add(part.address)  # (busy: a member of a group call under way, after the call)
                continue

            def done(index, call=call, part=part):
                call.done += 1
                call.last_batch_index = index
                if call.finished:
                    self.calls.remove(call)
                    self._log(f"done: {call.label}")

            out.append(_Entry(part.address, part.initial_address, part.words, part.label, part.external, done))
        return out

    # --- the batch ---

    def build_batch(self, cycle: int, ssn: int, slot: int, local_time) -> list:
        batch = P.batch_in_slot(self.channel, slot)
        self._groups_update()
        for call in [c for c in self.calls if c.group is not None]:
            self._try_start(call, slot)

        carry = self.carry if any(w != P.DELIMITER for w in self.carry) else []
        busy = self._members_busy() | ({self.carry_address} if carry else set())
        entries = self._group_entries(batch) + self._call_entries(batch, busy)

        chosen, skipped, held = [], [], set()
        ias = 0
        used = len(carry) if carry else 1  # the rest, or the delimiter before the first message
        for e in entries:
            i = ias + (e.ia is not None)
            need = len(e.words) + 1 if e.words else 0
            if e.address not in held and i <= P.MAX_INITIAL_ADDRESSES and used + need <= message_room(slot, i):
                chosen.append(e)
                ias, used = i, used + need
            else:
                skipped.append(e)
                held.add(e.address)  # its receiver's later messages wait behind it (their numbers)

        # one message may run on: the highest address of the batch (it must be its last),
        # its header and at least one word here; none while a group call has entries to come,
        # whose deadlines its rest could push out (except the call's own text)
        runon = None
        top = max((e.address for e in chosen if e.words), default=-1)
        first_skipped = set()
        for e in skipped:
            first = e.address not in first_skipped
            first_skipped.add(e.address)
            if not first or not e.words or e.address <= top:
                continue  # (only the first waiting message of a receiver)
            i = ias + (e.ia is not None)
            if i > P.MAX_INITIAL_ADDRESSES or message_room(slot, i) - used < 3:
                continue
            own_text = e.address >> 4 == P.GROUP_INITIAL_ADDRESS
            if not own_text and (e.ia is None or any(g.open for g in self.groups)):
                continue  # (a pointer, two codewords, waits for room)
            runon, ias = e, i
            break

        room = message_room(slot, ias)
        message = list(carry[:room])
        self.carry = carry[room:]
        if self.carry:
            self._log(f"batch {P.BATCH_LETTERS[batch]}: {self.carry_label} runs on")
        elif not carry:
            message.append(P.DELIMITER)
        msgs = sorted((e for e in chosen if e.words), key=lambda e: e.address)
        if runon is not None:
            msgs.append(runon)
        for e in msgs:
            message += e.words + [P.DELIMITER]
        if len(message) > room:
            self.carry, message = message[room:], message[:room]
            self.carry_label, self.carry_address = runon.label, runon.address
            self._log(f"batch {P.BATCH_LETTERS[batch]}: {runon.label} runs on into the next batches (10.5)")
        message += [P.DELIMITER] * (room - len(message))

        on_air = chosen + ([runon] if runon is not None else [])
        addresses = sorted((e.ia for e in on_air if e.ia is not None), reverse=True)  # 5.4: highest first
        if not addresses and any(w != P.DELIMITER for w in message):
            addresses = [PAD]  # -5 7.1.2 Fig.4: a PAD occupies the address partition
        external = any(e.external for e in on_air if e.ia is not None)
        for e in on_air:
            self._log(f"batch {P.BATCH_LETTERS[batch]}: {e.label}")
            if e.done:
                e.done(self.batch_index)

        i = len(addresses)
        j = P.CODEBLOCK - (4 + i) % P.CODEBLOCK
        assert len(message) == message_room(slot, i)
        net = self.net
        first, second = P.system_information(net, cycle, ssn, batch)
        first = first & ~0b10 | (net.eti | int(external)) << 1
        ssi = P.supplementary_information(net, P.ssit_at(net, cycle, ssn, slot), local_time)
        head = [P.PREAMBLE, P.SYNC_WORD, bch.encode(first), bch.encode(second), bch.encode(ssi)]
        head += [bch.encode(a) for a in addresses] + [P.APT] * j

        bits = P.words_to_bits(head) + P.interleave(message)
        self.batch_index += 1
        self.clock += P.slot_length(slot) * bch.CODEWORD_BITS / P.BIT_RATE
        return bits

    def build_subsequence(self, cycle: int, ssn: int, local_time) -> list:
        self.net.validate()
        bits = []
        for slot in range(P.BATCHES):
            bits += self.build_batch(cycle, ssn, slot, local_time)
        assert len(bits) == P.BITS_PER_SUBSEQUENCE
        return bits
