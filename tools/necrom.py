#!/usr/bin/env python3
"""Decode NEC Universal Code Programmer (UCPV671) .ROM definition files.

The .ROM files that ship with NEC's DOS pager programmer are text files
(codeplug maps, field definitions, defaults) hidden behind a byte
substitution. Every group of four byte values (c >> 2) is XORed with its own
constant; CR and LF are left alone. The table below was recovered with known
plaintext (hex digits, field names such as "bit_rate" and "parity"). Bytes
from groups that are not solved yet come out as '?'.

    python3 tools/necrom.py ERM1BV3.ROM            # PA3E6-1B ERMES (Kobby), post June 1995
"""

import argparse
import sys

# group (cipher byte >> 2) -> XOR key
KEYS = {
    0x02: 0x29, 0x08: 0x29, 0x09: 0x53, 0x0A: 0x78, 0x0B: 0x74, 0x0C: 0x5B,
    0x0D: 0x57, 0x0E: 0x5C, 0x0F: 0x50, 0x10: 0x1F, 0x11: 0x13, 0x12: 0x38,
    0x13: 0x34, 0x14: 0x1B, 0x15: 0x17, 0x16: 0x1C, 0x17: 0x70, 0x19: 0x53,
    0x1A: 0x58, 0x1B: 0x54, 0x1C: 0x5B, 0x1D: 0x57, 0x1F: 0x30,
}
# Single bytes that do not follow their group's key. 0x61/0x63 look like halves of
# Shift-JIS brackets around titles and stay unknown.
SINGLE = {0x7B: "G"}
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


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom", help="NEC UCP .ROM file")
    ap.add_argument("-o", "--output", help="write decoded text here instead of stdout")
    args = ap.parse_args()
    with open(args.rom, "rb") as f:
        text = decode(f.read())
    if args.output:
        with open(args.output, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
