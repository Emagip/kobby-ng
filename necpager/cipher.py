"""NEC UCP v6.71 file scrambling (.ROM definition files and saved data files).

Every group of four byte values (c >> 2) is XORed with its own constant; CR and
LF are left alone, and a few bytes are exceptions. Recovered from known
plaintext; unsolved bytes decode as '?'.
"""

# group (cipher byte >> 2) -> XOR key
KEYS = {
    0x02: 0x29, 0x08: 0x29, 0x09: 0x53, 0x0A: 0x78, 0x0B: 0x74, 0x0C: 0x5B,
    0x0D: 0x57, 0x0E: 0x5C, 0x0F: 0x50, 0x10: 0x1F, 0x11: 0x13, 0x12: 0x38,
    0x13: 0x34, 0x14: 0x1B, 0x15: 0x17, 0x16: 0x1C, 0x17: 0x70, 0x19: 0x53,
    0x1A: 0x58, 0x1B: 0x54, 0x1C: 0x5B, 0x1D: 0x57, 0x1F: 0x30,
}
# Single bytes that do not follow their group's key. 0x61/0x63 look like halves of
# Shift-JIS brackets around titles and stay unknown.
SINGLE = {0x7B: "G", 0x5B: "'"}  # 0x5B: the apostrophe in "CUSTOMER'S", "'95", entry codes like 'p'
PASSTHROUGH = {0x0A, 0x0D}


def decode(data: bytes, unknown: str = "?") -> str:
    out = []
    for c in data:
        if c in PASSTHROUGH:
            out.append(chr(c))
        elif c in SINGLE:
            out.append(SINGLE[c])
        elif c >> 2 in KEYS:
            out.append(chr(c ^ KEYS[c >> 2]))
        else:
            out.append(unknown)
    return "".join(out)


def encode(text: str) -> bytes:
    """Inverse of decode() for the characters the table covers."""
    table = {}
    for c in range(256):
        if c in PASSTHROUGH:
            table[chr(c)] = c
        elif c in SINGLE:
            table.setdefault(SINGLE[c], c)
        elif c >> 2 in KEYS:
            table.setdefault(chr(c ^ KEYS[c >> 2]), c)
    try:
        return bytes(table[ch] for ch in text)
    except KeyError as e:
        raise ValueError(f"character {e.args[0]!r} has no known cipher byte") from None
