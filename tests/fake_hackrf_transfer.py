#!/usr/bin/env python3
"""Stand-in for `hackrf_transfer -t /dev/stdin` that consumes samples at the real rate.

Models libhackrf's TX path: 4 USB transfers of 262144 bytes. The radio empties one
every 262144 / (2 * rate) seconds, and each emptied transfer is refilled with a
blocking read from stdin. If the refill is late, the real HackRF falls behind
(a gap on air, lower MB/s in the per-second report). This tallies those gaps.

    tools/kobby_tx.py page ... --hackrf --hackrf-transfer tests/fake_hackrf_transfer.py
"""

import argparse
import sys
import time

TRANSFER = 262144
TRANSFERS = 4


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-t", dest="file", required=True)
    ap.add_argument("-s", dest="rate", type=float, required=True)
    ap.add_argument("-f", dest="freq")
    ap.add_argument("-x", dest="gain")
    ap.add_argument("-a", dest="amp")
    args = ap.parse_args()

    src = sys.stdin.buffer if args.file in ("-", "/dev/stdin") else open(args.file, "rb")
    period = TRANSFER / (2 * args.rate)
    consumed = []  # time each transfer goes on air
    stall = 0.0
    stalls = 0
    last_report, bytes_since = None, 0
    k = 0
    while True:
        if k >= TRANSFERS:  # wait for a transfer to free up
            delay = consumed[k - TRANSFERS] - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        data = src.read(TRANSFER)
        if not data:
            break
        ready = time.monotonic()
        if k < TRANSFERS:
            on_air = ready + (TRANSFERS - 1 - k) * period if k == 0 else consumed[0] + k * period
            if k == 0:
                last_report = on_air
        else:
            nominal = consumed[k - 1] + period
            on_air = max(nominal, ready)
            if ready > nominal:
                stall += ready - nominal
                stalls += 1
        consumed.append(on_air)
        bytes_since += len(data)
        if ready - last_report >= 1.0:
            print(f" {bytes_since / 1e6:.1f} MB / {ready - last_report:.3f} sec = "
                  f"{bytes_since / 1e6 / (ready - last_report):.1f} MB/second (fake)", file=sys.stderr, flush=True)
            last_report, bytes_since = ready, 0
        k += 1
    air = k * period
    print(f"fake_hackrf_transfer: {air:.1f} s of samples, {stalls} late refills, "
          f"{stall * 1000:.0f} ms of gaps ({100 * stall / max(air, 1e-9):.2f} %)", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
