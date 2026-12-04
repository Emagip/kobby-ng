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


def _parse_message_words(words, tolerance=RAW_WORD_TOLERANCE, lsb_first_chars=False):
    """Split a decoded message partition into messages."""
    messages = []
    current = None
    for raw in words:
        if _hamming(raw, P.DELIMITER) <= tolerance:
            if current:
                messages.append(current)
            current = []
            continue
        if current is None:
            continue  # continuation of a message from an earlier batch: not handled
        current.append(raw)
    out = []
    for cws in messages:
        if len(cws) < 2:
            continue
        infos, corrected, errors = [], 0, 0
        for cw in cws:
            info, n = bch.decode(cw)
            if info is None:
                errors += 1
                info = cw >> 12
            else:
                corrected += n
            infos.append(info)
        header = infos[0] << 18 | infos[1]
        msg = Message(
            address=header >> 14,
            number=header >> 9 & 0x1F,
            external=header >> 8 & 1,
            aii=header >> 7 & 1,
            vif=header & 0x7F,
            corrected=corrected,
            errors=errors,
        )
        data = []
        for info in infos[2:]:
            data += [info >> (17 - i) & 1 for i in range(18)]
        if not msg.aii:
            cat = msg.vif >> 4 & 3
            msg.category = {v: k for k, v in P.CATEGORIES.items()}[cat]
            if cat == P.CATEGORIES["alpha"]:
                codes = []
                for i in range(0, len(data) - 6, 7):
                    bits = data[i : i + 7]
                    if lsb_first_chars:
                        bits = bits[::-1]
                    codes.append(_word(bits))
                msg.text = charset.decode_alpha(codes)
            elif cat == P.CATEGORIES["numeric"]:
                codes = [_word(data[i : i + 4]) for i in range(0, len(data) - 3, 4)]
                msg.text = charset.decode_numeric(codes).rstrip()
            elif cat == P.CATEGORIES["data"]:
                msg.text = "".join(map(str, data)).rstrip("0")[:-1]
        out.append(msg)
    return out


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
    b.messages = _parse_message_words(msg_words, lsb_first_chars=lsb_first_chars)
    b.corrected, b.errors = corrected, errors
    return b


def decode(freq: np.ndarray, channel: int = 1, threshold: float = 0.6, lsb_first_chars: bool = False) -> list:
    out = []
    for start in find_sync(freq, threshold):
        b = decode_batch(freq, start, channel, lsb_first_chars)
        if b is not None:
            out.append(b)
    return out
