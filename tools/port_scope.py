#!/usr/bin/env python3
"""Measure the pager's reply on the programming port (needs tools/arduino/kobby_scope on the Uno).

    tools/port_scope.py /dev/ttyACM0            # send STX, record, decode (3 tries)
    tools/port_scope.py /dev/ttyACM0 --listen   # only record (e.g. while powering on)

Prints the pulse widths, the bit rate that best fits them, and the bytes decoded
at that rate (as 7E1 with a parity check, and as 8N1). Normal polarity: idle high.
"""

import argparse
import os
import select
import termios
import time


def open_port(path: str) -> int:
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY)
    a = termios.tcgetattr(fd)
    a[0] = a[1] = a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = a[5] = termios.B115200
    a[6][termios.VMIN], a[6][termios.VTIME] = 0, 1
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return fd


def read_lines(fd: int, until: str, timeout: float = 3.0) -> list:
    buf, end = b"", time.monotonic() + timeout
    while time.monotonic() < end:
        r, _, _ = select.select([fd], [], [], 0.1)
        if r:
            buf += os.read(fd, 4096)
            if (until + "\r\n").encode() in buf:
                break
    return buf.decode(errors="replace").splitlines()


def best_bit_time(widths: list) -> float:
    """Bit time (us) for which all pulse widths are closest to whole numbers of bits."""
    best = None
    for us in range(600, 1300):
        err = sum(abs(w / us - max(1, round(w / us))) for w in widths)
        if best is None or err < best[0] - 1e-9:
            best = (err, us)
    return float(best[1])


def decode(initial: int, edges: list, bit_us: float, end_us: float) -> list:
    def level_at(t: float) -> int:
        lvl = initial
        for et, el in edges:
            if et > t:
                break
            lvl = el
        return lvl

    frames, i = [], 0
    idle = initial  # start bits leave the idle level: falls when idle high, rises when idle low
    falls = [et for et, el in edges if el != idle]
    t_next = -1.0
    for f in falls:
        if f < t_next:
            continue
        bits = [level_at(f + bit_us * (k + 1.5)) ^ (1 - idle) for k in range(9)]
        value = sum(b << k for k, b in enumerate(bits[:8]))
        frames.append((f, value, bits[8]))
        t_next = f + bit_us * 9.5
    return frames


def show(lines: list):
    initial, edges = None, []
    for ln in lines:
        p = ln.split()
        if p and p[0] == "I":
            initial = int(p[1])
        elif p and p[0] == "E":
            edges.append((int(p[1]), int(p[2])))
    if initial is None:
        print("  no data from the Uno (is kobby_scope flashed?)")
        return
    print(f"  idle level {initial}, {len(edges)} edges")
    if not edges:
        print("  no reply")
        return
    widths = [b[0] - a[0] for a, b in zip(edges, edges[1:])]
    print("  pulses (us, level): " + " ".join(f"{w}:{edges[k][1]}" for k, w in enumerate(widths)))
    bit = best_bit_time([w for w in widths if w < 8000]) if widths else 833.0
    print(f"  best-fitting bit time {bit:.0f} us = {1e6 / bit:.0f} bit/s (1200 bit/s = 833 us)")
    for rate_us, name in ((bit, "fitted"), (833.33, "1200")):
        for f, v, stop in decode(initial, edges, rate_us, edges[-1][0]):
            d7, par = v & 0x7F, v >> 7
            ok = (bin(d7).count("1") + par) % 2 == 0
            ch = chr(d7) if 32 <= d7 < 127 else {2: "STX", 3: "ETX", 6: "ACK", 0x15: "NAK", 5: "ENQ"}.get(d7, "")
            print(f"    at {name:>6}: t={f:6d} us  8N1 0x{v:02x}  7E1 0x{d7:02x} {ch:<3} parity {'ok' if ok else 'BAD'}"
                  f"  stop {'ok' if stop else 'BAD'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("port")
    ap.add_argument("--listen", action="store_true", help="record only, don't send STX")
    ap.add_argument("--tries", type=int, default=3)
    ap.add_argument("--wait", type=float, default=0,
                    help="open the port (resetting the Uno) first, then record for this many seconds while "
                         "the pager is powered on, then send. Opening the port later knocks the pager out of "
                         "programming mode.")
    ap.add_argument("--polarity", choices=("normal", "inverted", "both"), default="both",
                    help="how to send STX (default: alternate both)")
    args = ap.parse_args()
    fd = open_port(args.port)
    time.sleep(2.0)  # Uno reset on open
    termios.tcflush(fd, termios.TCIFLUSH)
    if args.wait:
        print(f"Uno ready. Power the pager off and on NOW; recording for {args.wait:.0f} s...", flush=True)
        end = time.monotonic() + args.wait
        while time.monotonic() < end:
            os.write(fd, b"r")
            lines = read_lines(fd, "D")
            if any(ln.startswith("E ") for ln in lines):
                print(f"activity at {args.wait - (end - time.monotonic()):.1f} s:")
                show(lines)
        print("sending now", flush=True)
    modes = {"normal": [b"g"], "inverted": [b"G"], "both": [b"G", b"g"]}[args.polarity]
    if args.polarity == "both":  # all inverted tries first, normal ones only if those fail
        modes = [b"G"]
    for n in range(args.tries):
        for m in modes:
            os.write(fd, b"r" if args.listen else m)
            print(f"try {n + 1}" + ("" if args.listen else f", STX sent {'inverted' if m == b'G' else 'normal'}") + ":")
            show(read_lines(fd, "D"))
            time.sleep(0.5)
    if args.polarity == "both" and not args.listen:
        for n in range(args.tries):
            os.write(fd, b"g")
            print(f"try {n + 1}, STX sent normal:")
            show(read_lines(fd, "D"))
            time.sleep(0.5)
    os.close(fd)


if __name__ == "__main__":
    main()
