"""ERMES shortened cyclic BCH(30,18) code (ETS 300 133-4 clause 6).

g(x) = x^12 + x^11 + x^9 + x^7 + x^6 + x^3 + x^2 + 1, minimum distance 6:
any two bit errors can be corrected, three detected.

A codeword is a 30-bit int, transmitted MSB first: 18 information bits
(c29..c12) followed by 12 check bits (c11..c0).
"""

GENERATOR = 0b1_1010_1100_1101  # 0x1ACD
INFO_BITS = 18
CHECK_BITS = 12
CODEWORD_BITS = 30
INFO_MASK = (1 << INFO_BITS) - 1
CODEWORD_MASK = (1 << CODEWORD_BITS) - 1


def _remainder(value: int) -> int:
    """Remainder of a 30-bit polynomial divided by g(x)."""
    for bit in range(CODEWORD_BITS - 1, CHECK_BITS - 1, -1):
        if value >> bit & 1:
            value ^= GENERATOR << (bit - CHECK_BITS)
    return value


def encode(info: int) -> int:
    """Return the 30-bit codeword for an 18-bit information word."""
    if not 0 <= info <= INFO_MASK:
        raise ValueError(f"information word out of range: {info:#x}")
    shifted = info << CHECK_BITS
    return shifted | _remainder(shifted)


def syndrome(codeword: int) -> int:
    return _remainder(codeword & CODEWORD_MASK)


def _build_error_table() -> dict:
    table = {}
    for i in range(CODEWORD_BITS):
        table[syndrome(1 << i)] = 1 << i
    for i in range(CODEWORD_BITS):
        for j in range(i + 1, CODEWORD_BITS):
            pattern = (1 << i) | (1 << j)
            table.setdefault(syndrome(pattern), pattern)
    return table


_ERRORS = _build_error_table()


def decode(codeword: int):
    """Correct up to two errors.

    Returns (info, corrected_bits), or (None, -1) when the word is uncorrectable.
    """
    s = syndrome(codeword)
    if s == 0:
        return codeword >> CHECK_BITS, 0
    pattern = _ERRORS.get(s)
    if pattern is None:
        return None, -1
    fixed = codeword ^ pattern
    return fixed >> CHECK_BITS, bin(pattern).count("1")
