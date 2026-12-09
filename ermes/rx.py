"""Reference ERMES receiver: frequency samples (50 kHz) -> batches -> messages.

Used for loopback tests of the transmitter and for checking real captures,
for example an rtl_sdr recording of what the HackRF sends.
"""

from dataclasses import dataclass, field

import numpy as np

from . import bch, charset, protocol as P
from .modem import INTERMEDIATE_SPS, bits_to_levels, levels_to_bits

SPS = INTERMEDIATE_SPS
SYNC_BITS = [P.PREAMBLE >> (29 - i) & 1 for i in range(30)] + [P.SYNC_WORD >> (29 - i) & 1 for i in range(30)]
SYNC_LEVELS = bits_to_levels(SYNC_BITS)
RAW_WORD_TOLERANCE = 2  # APT and delimiter are >= 6 bits from every codeword


@dataclass
class Message:
    address: int
    number: int
    external: int
    aii: int
    vif: int
    category: str = ""
    text: str = ""
    corrected: int = 0
    errors: int = 0
    ait: int = None  # additional information type, when aii = 1
    ain: int = None
    opid: int = None  # home operator of an external receiver
    link_counter: int = None  # long messages: bits still to come, this part included
    data_bits: int = 0  # message bits in this part (EOM and filler not counted)
    charset: int = None
    urgent: bool = False
    alert: int = 0
    ctap: int = None  # group call pointer sent to this receiver
    remote: dict = None  # remote programming content
    batch: int = None  # batch the message started in

    @property
    def batch_letter(self):
        return P.BATCH_LETTERS[self.address & 0xF]


@dataclass
class Batch:
    start: int  # sample index at 50 kHz
    country: int
    operator: int
    paging_area: int
    eti: int
    bai: int
    fsi: int
    cycle: int
    ssn: int
    batch: int
    ssit: int
    ssif: int
    initial_addresses: list = field(default_factory=list)
    messages: list = field(default_factory=list)
    message_words: list = field(default_factory=list)
    corrected: int = 0
    errors: int = 0

    @property
    def letter(self):
        return P.BATCH_LETTERS[self.batch]


def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def _word(bits) -> int:
    w = 0
    for b in bits:
        w = w << 1 | int(b)
    return w


def _correlate(freq: np.ndarray, template: np.ndarray) -> np.ndarray:
    n = freq.size + template.size
    size = 1 << (n - 1).bit_length()
    f = np.fft.rfft(freq, size)
    t = np.fft.rfft(template[::-1], size)
    full = np.fft.irfft(f * t, size)
    return full[template.size - 1 : freq.size]


def find_sync(freq: np.ndarray, threshold: float = 0.6) -> list:
    """Sample indices where a batch (preamble + sync word) starts."""
    template = np.repeat(SYNC_LEVELS - SYNC_LEVELS.mean(), SPS)
    template /= np.linalg.norm(template)
    if freq.size < template.size:
        return []
    corr = _correlate(freq, template)
    window = template.size
    energy = np.sqrt(np.maximum(np.convolve(freq**2, np.ones(window), mode="valid"), 1e-12))
    norm = corr[: energy.size] / energy
    peaks = []
    i = 0
    min_gap = (P.SHORT_BATCH - 1) * 15 * SPS  # batches are at least 154 codewords apart
    while i < norm.size:
        if norm[i] >= threshold:
            j = min(i + SPS * 4, norm.size)
            best = i + int(np.argmax(norm[i:j]))
            peaks.append(best)
            i = best + min_gap
        else:
            i += 1
    return peaks


def slice_symbols(freq: np.ndarray, start: int, count: int) -> np.ndarray:
    """Sample `count` symbols from `start`, return integer levels -3..3."""
    idx = start + SPS // 2 + SPS * np.arange(count)
    idx = idx[idx < freq.size]
    pre = freq[start + SPS // 2 : start + SPS * 15 : SPS]  # preamble: levels -3/+3 only
    scale = np.mean(np.abs(pre)) / 3 if pre.size else 1.0
    centre = np.mean(pre) if pre.size else 0.0
    v = (freq[idx] - centre) / max(scale, 1e-9)
    return np.select([v > 2, v > 0, v > -2], [3, 1, -1], -3)


def _split_messages(words, tolerance=RAW_WORD_TOLERANCE):
    """Split a stream of message-partition words at delimiters.

    Returns (head, messages): `head` is the words before the first delimiter (the
    end of a message continued from an earlier batch, 10.5), `messages` the
    delimited messages. The last one may be cut off (continued in the next batch);
    it is returned as `tail` instead when the stream does not end on a delimiter.
    """
    head, messages, current = [], [], None
    for raw in words:
        if _hamming(raw, P.DELIMITER) <= tolerance:
            if current:
                messages.append(current)
            current = []
        elif current is None:
            head.append(raw)
        else:
            current.append(raw)
    tail = current or []
    return head, messages, tail


def _infos(cws):
    infos, corrected, errors = [], 0, 0
    for cw in cws:
        info, n = bch.decode(cw)
        if info is None:
            errors += 1
            info = cw >> 12
        else:
            corrected += n
        infos.append(info)
    return infos, corrected, errors


def _take(bits, n):
    return _word(bits[:n]), bits[n:]


def _decode_text(msg, data, lsb_first_chars, final=True):
    cat = P.CATEGORIES[msg.category]
    if cat == P.CATEGORIES["alpha"]:
        codes = []
        for i in range(0, len(data) - 6, 7):
            bits = data[i : i + 7]
            if lsb_first_chars:
                bits = bits[::-1]
            codes.append(_word(bits))
        msg.text = charset.decode_alpha(codes, msg.charset)
        msg.data_bits = 7 * (codes.index(charset.EOM) if charset.EOM in codes else len(codes))
    elif cat == P.CATEGORIES["numeric"]:
        codes = [_word(data[i : i + 4]) for i in range(0, len(data) - 3, 4)]
        text = charset.decode_numeric(codes)
        msg.text = text.rstrip() if final else text
        msg.data_bits = 4 * len(text) if not final else 4 * len(msg.text)
    elif cat == P.CATEGORIES["data"]:
        text = "".join(map(str, data))
        msg.text = text.rstrip("0")[:-1] if final else text
        msg.data_bits = len(msg.text)


def parse_message(cws, lsb_first_chars=False):
    """One message (header + OPID/AIF + data codewords) -> Message, or None if too short."""
    if len(cws) < 2:
        return None
    infos, corrected, errors = _infos(cws)
    head = infos[0] << 18 | infos[1]
    msg = Message(address=head >> 14, number=head >> 9 & 0x1F, external=head >> 8 & 1, aii=head >> 7 & 1,
                  vif=head & 0x7F, corrected=corrected, errors=errors)
    payload = []
    for info in infos[2:]:
        payload += [info >> (17 - i) & 1 for i in range(18)]

    def skip_to_word(rest):
        used = len(payload) - len(rest)
        return rest[-(-used // 18) * 18 - used:] if used % 18 else rest

    rest = payload
    if msg.external:
        msg.opid, rest = _take(rest, 13)
    if not msg.aii:
        if msg.external:
            rest = skip_to_word(rest)
        msg.category = P.CATEGORY_NAMES[msg.vif >> 4 & 3]
        msg.urgent, msg.alert = bool(msg.vif >> 3 & 1), msg.vif & 7
        _decode_text(msg, rest, lsb_first_chars)
        return msg
    msg.ait, msg.ain = msg.vif >> 4 & 7, msg.vif & 0xF
    if msg.ait in (P.AIT_LONG_FIRST, P.AIT_LONG_NEXT, P.AIT_LONG_FIRST_CHARSET, P.AIT_LONG_NEXT_CHARSET):
        msg.urgent, msg.alert = bool(msg.ain >> 3), msg.ain & 7
        cat, rest = _take(rest, 2)
        msg.category = P.CATEGORY_NAMES[cat]
        msg.link_counter, rest = _take(rest, 16)
        if msg.ait in (P.AIT_LONG_FIRST_CHARSET, P.AIT_LONG_NEXT_CHARSET):
            msg.charset, rest = _take(rest, 5)
            rest = rest[2:]
        data = skip_to_word(rest)
        # the last part is the one that holds everything the link counter says is left
        _decode_text(msg, data, lsb_first_chars, final=msg.link_counter <= len(data))
    elif msg.ait == P.AIT_CTAP:
        msg.ctap = msg.ain
    elif msg.ait == P.AIT_MISC and msg.ain == P.MISC_CHARSET:
        umi, rest = _take(rest, 1)
        msg.urgent = bool(umi)
        msg.alert, rest = _take(rest, 3)
        msg.charset, rest = _take(rest, 5)
        cat, rest = _take(rest, 2)
        msg.category = P.CATEGORY_NAMES[cat]
        _decode_text(msg, skip_to_word(rest), lsb_first_chars)
    elif msg.ait == P.AIT_REMOTE:
        what = {v: k for k, v in P.REMOTE_AIN.items()}.get(msg.ain, f"AIN {msg.ain:04b}")
        f, rest = _take(rest, 2)
        remote = {"what": what, "function": {0: "add", 1: "remove", 2: "default"}.get(f, "reserved")}
        if what in ("address", "paging_area", "operator"):
            remote["opid"], rest = _take(rest, 13)
            if what == "address":
                remote["initial_address"], rest = _take(rest, 18)
            elif what == "paging_area":
                remote["paging_area"], rest = _take(rest, 6)
        elif what in ("home_ss", "away_ss"):
            remote["sm"], rest = _take(rest, 5)
            remote["nl"], rest = _take(rest, 3)
        msg.remote = remote
    return msg


def _parse_message_words(words, tolerance=RAW_WORD_TOLERANCE, lsb_first_chars=False):
    """Messages that start and end inside one message partition."""
    _, messages, _ = _split_messages(words, tolerance)
    return [m for m in (parse_message(c, lsb_first_chars) for c in messages) if m is not None]


def decode_batch(freq: np.ndarray, start: int, channel: int = 1, lsb_first_chars: bool = False):
    """Decode the batch that starts at `start`; None if it cannot be read."""
    max_symbols = P.LONG_BATCH * 15
    levels = slice_symbols(freq, start, max_symbols)
    if levels.size < P.SHORT_BATCH * 15:
        return None
    bits = levels_to_bits(levels)
    words = [_word(bits[i : i + 30]) for i in range(0, bits.size - 29, 30)]
    if _hamming(words[1], P.SYNC_WORD) > RAW_WORD_TOLERANCE:
        return None
    infos, corrected, errors = [], 0, 0
    for cw in words[2:5]:
        info, n = bch.decode(cw)
        if info is None:
            return None
        infos.append(info)
        corrected += n
    si1, si2, ssi = infos
    b = Batch(
        start=start,
        country=si1 >> 11,
        operator=si1 >> 8 & 7,
        paging_area=si1 >> 2 & 0x3F,
        eti=si1 >> 1 & 1,
        bai=si1 & 1,
        fsi=si2 >> 13,
        cycle=si2 >> 7 & 0x3F,
        ssn=si2 >> 4 & 7,
        batch=si2 & 0xF,
        ssit=ssi >> 14,
        ssif=ssi & 0x3FFF,
    )
    pos = P.BATCH_OVERHEAD
    while pos < len(words) and _hamming(words[pos], P.APT) > RAW_WORD_TOLERANCE:
        info, n = bch.decode(words[pos])
        if info is None:
            errors += 1
        else:
            b.initial_addresses.append(info)
            corrected += n
        pos += 1
    i = pos - P.BATCH_OVERHEAD
    j = P.CODEBLOCK - (4 + i) % P.CODEBLOCK
    length = P.slot_length(P.slot_of_batch(channel, b.batch))
    k = (length - P.BATCH_OVERHEAD - i - j) // P.CODEBLOCK
    msg_start = (P.BATCH_OVERHEAD + i + j) * 30
    msg_bits = bits[msg_start : msg_start + k * P.CODEBLOCK * 30]
    msg_words = []
    for blk in range(len(msg_bits) // 270):
        block = msg_bits[blk * 270 : (blk + 1) * 270].reshape(30, 9)  # column-wise
        for row in range(9):
            msg_words.append(_word(block[:, row]))
    b.message_words = msg_words
    b.messages = _parse_message_words(msg_words, lsb_first_chars=lsb_first_chars)
    for m in b.messages:
        m.batch = b.batch
    b.corrected, b.errors = corrected, errors
    return b


def link_batches(batches, channel: int = 1, lsb_first_chars: bool = False):
    """Re-parse the message partitions of consecutive batches as one stream, so a
    message cut at the end of a batch is completed from the next ones (10.5, 10.6).
    Each message is listed in the batch where it started."""
    carry, carry_batch, prev = [], None, None
    for b in batches:
        expected = None
        if prev is not None:
            slot = P.slot_of_batch(channel, prev.batch)
            expected = prev.start + P.slot_length(slot) * 15 * SPS
        if prev is None or abs(b.start - expected) > 4 * SPS:
            carry, carry_batch = [], None  # gap: anything cut off is lost
        head, messages, tail = _split_messages(b.message_words)
        found = []
        if carry and carry_batch is not None:
            done = carry + head
            if messages or tail or len(head) < len(b.message_words):
                m = parse_message(done, lsb_first_chars)
                if m is not None:
                    m.batch = carry_batch.batch
                    carry_batch.messages.append(m)
                carry = []
            else:
                carry = done  # the whole partition is still the same message
        for cws in messages:
            m = parse_message(cws, lsb_first_chars)
            if m is not None:
                m.batch = b.batch
                found.append(m)
        b.messages = found
        if tail:
            carry, carry_batch = tail, b
        elif not carry:
            carry_batch = None
        prev = b
    return batches


def decode(freq: np.ndarray, channel: int = 1, threshold: float = 0.6, lsb_first_chars: bool = False) -> list:
    out = []
    for start in find_sync(freq, threshold):
        b = decode_batch(freq, start, channel, lsb_first_chars)
        if b is not None:
            out.append(b)
    return link_batches(out, channel, lsb_first_chars)


def messages(batches) -> list:
    return [m for b in batches for m in b.messages]


def network_edition(batches) -> int:
    """2 if the network sent its I1 version (SSIT 0010, edition 2 only), else 1."""
    return 2 if any(b.ssit == 2 for b in batches) else 1


def assemble_long(msgs, edition: int = 1) -> list:
    """Join long-message parts (same address and number) into one Message each, in
    order of arrival. A message is complete when its link counters add up (10.4).

    Edition 2 marks the first part (AIT 000 / 110): an AIT 001 part with nothing before it is
    the rest of a message whose start was missed. Edition 1 sends AIT 001 in every part (-4
    ed.1 6.5.1.2.1 p.18): a part that opens a message is taken as its first (`edition`: see
    network_edition()). A part whose link counter does not continue the one before starts a
    new message, and what came before it is incomplete."""
    out, open_parts = [], {}
    for m in msgs:
        if m.ait not in (P.AIT_LONG_FIRST, P.AIT_LONG_NEXT, P.AIT_LONG_FIRST_CHARSET, P.AIT_LONG_NEXT_CHARSET):
            out.append(m)
            continue
        key = (m.address, m.number)
        first = m.ait in (P.AIT_LONG_FIRST, P.AIT_LONG_FIRST_CHARSET)
        state = open_parts.get(key)
        broken = state is not None and not first and m.link_counter != state["left"]
        if broken:
            state["msg"].ain = None  # a part is missing: what came so far is incomplete
            del open_parts[key]
            state = None
        if first or state is None:
            # edition 1: a part that opens a message is its first, unless it follows a broken one
            edition1 = edition < 2 and m.ait == P.AIT_LONG_NEXT and not broken
            open_parts[key] = {"msg": Message(m.address, m.number, m.external, 1, m.vif, m.category, "",
                                              opid=m.opid, charset=m.charset, urgent=m.urgent, alert=m.alert,
                                              link_counter=m.link_counter, batch=m.batch, ait=m.ait),
                               "complete_start": first or edition1, "left": m.link_counter}
            out.append(open_parts[key]["msg"])
        open_parts[key]["left"] -= m.data_bits
        whole = open_parts[key]["msg"]
        whole.text += m.text
        whole.data_bits += m.data_bits
        whole.corrected += m.corrected
        whole.errors += m.errors
        if m.link_counter == m.data_bits:  # nothing left to come
            whole.ain = 0 if open_parts[key]["complete_start"] else None  # ain 0 marks complete
            del open_parts[key]
    for state in open_parts.values():
        state["msg"].ain = None  # incomplete
    return out


def resolve_group_calls(msgs) -> list:
    """[(member addresses, member numbers, CTA message)] for group calls (10.3)."""
    pointers, calls = {}, []
    for m in msgs:
        if m.ctap is not None:
            pointers.setdefault(m.ctap, []).append(m)
        elif m.address >> 4 == P.GROUP_INITIAL_ADDRESS and m.number == 0:
            members = pointers.pop(m.address & 0xF, [])
            calls.append(([x.address for x in members], [x.number for x in members], m))
    return calls
