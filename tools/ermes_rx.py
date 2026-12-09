#!/usr/bin/env python3
"""Decode ERMES from a raw IQ capture (rtl_sdr .cu8, hackrf .cs8, .cs16, .cf32).

Use it to check what the transmitter actually puts on air, e.g. with an
RTL-SDR next to the HackRF:

    rtl_sdr -f 169425000 -s 1000000 -n 30000000 capture.cu8
    tools/ermes_rx.py capture.cu8 --sample-rate 1e6

or to check a generated file without any radio:

    tools/kobby_tx.py page --address 0x123456 --text hi --out test.cs8 --duration 24
    tools/ermes_rx.py test.cs8 --sample-rate 2e6 --if-offset 250e3
"""

import argparse
import os
import sys

import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from ermes import modem, protocol as P, rx  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("capture")
    ap.add_argument("--format", choices=("cu8", "cs8", "cs16", "cf32"), help="default from the file extension")
    ap.add_argument("--sample-rate", type=float, required=True, help="multiple of 50 kHz")
    ap.add_argument("--if-offset", type=float, default=0.0, help="signal frequency relative to the capture centre")
    ap.add_argument("--tuned", type=float,
                    help="capture centre frequency in Hz; sets --if-offset from --channel (handy for multi-channel files)")
    ap.add_argument("--channel", type=int, default=1, help="ERMES channel the capture is on (sets the long-batch slot)")
    ap.add_argument("--threshold", type=float, default=0.6, help="sync correlation threshold 0-1")
    ap.add_argument("--lsb-chars", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true", help="list every batch, not only those with traffic")
    args = ap.parse_args()

    fmt = args.format or {".cu8": "cu8", ".cs8": "cs8", ".cs16": "cs16", ".c16": "cs16", ".cf32": "cf32"}.get(
        os.path.splitext(args.capture)[1].lower(), "cu8")
    with open(args.capture, "rb") as f:
        iq = modem.load_iq(f.read(), fmt)
    print(f"{args.capture}: {iq.size / args.sample_rate:.1f} s of {fmt} at {args.sample_rate / 1e6:g} Msps")

    if args.tuned:
        args.if_offset = P.channel_frequency(args.channel) - args.tuned
        print(f"channel {args.channel}: {args.if_offset / 1e3:+.1f} kHz from the tuned centre")
    freq = modem.discriminate(iq, args.sample_rate, args.if_offset)
    print(f"mean frequency offset {np.mean(freq):+.0f} Hz (large values mean tuning or ppm error)")
    batches = rx.decode(freq, args.channel, args.threshold, args.lsb_chars)
    print(f"{len(batches)} batches decoded")
    for b in batches:
        t = b.start / modem.INTERMEDIATE_RATE
        if args.verbose or b.initial_addresses or b.messages:
            print(f"{t:8.3f}s  batch {b.letter}  cycle {b.cycle:2d} ssn {b.ssn}  country {b.country:02d} "
                  f"op {b.operator} pa {b.paging_area} fsi {b.fsi}  ssit {b.ssit} ssif 0x{b.ssif:04X}  "
                  f"IA {b.initial_addresses}  fixed {b.corrected} bad {b.errors}")
        for m in b.messages:
            print(f"          -> {describe(m)}  fixed {m.corrected} bad {m.errors}")
    msgs = rx.messages(batches)
    edition = rx.network_edition(batches)
    longs = [m for m in rx.assemble_long(msgs, edition) if m.ait is not None and m.link_counter is not None]
    groups = rx.resolve_group_calls(msgs)
    if longs or groups:
        print("assembled:")
    for m in longs:
        state = "complete" if m.ain == 0 else "INCOMPLETE"
        print(f"  long message 0x{m.address:06X} #{m.number} {m.category}, {m.data_bits}/{m.link_counter} bits, "
              f"{state}: {m.text!r}")
    for members, numbers, cta in groups:
        who = ", ".join(f"0x{a:06X} #{n}" for a, n in zip(members, numbers)) or "(members not received)"
        print(f"  group call to {who}: {cta.category} {cta.text!r}")


def describe(m) -> str:
    to = f"0x{m.address:06X} (batch {m.batch_letter}) #{m.number}"
    if m.external:
        to += f" roaming, home OPID 0x{m.opid:04X}"
    flags = (" urgent" if m.urgent else "") + (f" alert {m.alert}" if m.alert else "")
    if m.address >> 4 == P.GROUP_INITIAL_ADDRESS:
        to = f"CTA 0x{m.address:06X} (group pointer {m.address & 0xF}) #{m.number}"
    if m.ait is None:
        return f"{to}{flags} {m.category}: {m.text!r}"
    if m.ctap is not None:
        return f"{to}: group call follows on pointer {m.ctap}"
    if m.remote is not None:
        return f"{to}: REMOTE PROGRAMMING {m.remote}"
    if m.ait == P.AIT_MISC and m.ain == P.MISC_RETRANSMIT_NUMBER:
        return f"{to}: latest message number"
    if m.link_counter is not None:
        return f"{to}{flags} long-message part, {m.data_bits}/{m.link_counter} bits {m.category}: {m.text!r}"
    cs = f" charset {m.charset}" if m.charset is not None else ""
    return f"{to}{flags}{cs} {m.category}: {m.text!r}"


if __name__ == "__main__":
    main()
