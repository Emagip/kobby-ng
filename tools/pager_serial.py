#!/usr/bin/env python3
"""Listen to (and optionally talk to) the pager's programming port. Read-only by default.

Through tools/arduino/kobby_bridge (an inverting USB bridge), or any adapter that
already gives the right polarity:

    tools/pager_serial.py /dev/ttyACM0                 # show everything the pager sends
    tools/pager_serial.py /dev/ttyACM0 --send "1B 52"  # send bytes (hex), then listen
    tools/pager_serial.py /dev/ttyACM0 --log port.log  # also keep a raw copy

The port runs at 8N1. NEC's programmer uses 7E1, which has the same frame length:
each byte is shown both ways, with bit 7 as the parity bit, so either format can
be read from the output. Then insert the pager battery with the cable attached
(three beeps = programming mode) and watch what arrives.
"""

import argparse
import os
import select
import sys
import termios
import time

BAUDS = {1200: termios.B1200, 2400: termios.B2400, 4800: termios.B4800, 9600: termios.B9600}


def open_port(path: str, baud: int) -> int:
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0  # iflag: raw, no parity check / strip / flow control
    attrs[1] = 0  # oflag
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL  # 8N1
    attrs[3] = 0  # lflag
    attrs[4] = attrs[5] = BAUDS[baud]
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    termios.tcflush(fd, termios.TCIOFLUSH)
    return fd


def even_parity_ok(byte: int) -> bool:
    """7E1 seen as 8N1: 7 data bits plus parity in bit 7, even number of ones overall."""
    return bin(byte).count("1") % 2 == 0


def show(data: bytes, t: float):
    for i in range(0, len(data), 16):
        chunk = data[i:i + 16]
        hexes = " ".join(f"{b:02x}" for b in chunk)
        as8 = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
        as7 = "".join(chr(b & 0x7F) if 32 <= (b & 0x7F) < 127 else "." for b in chunk)
        par = "".join("." if even_parity_ok(b) else "!" for b in chunk)
        print(f"{t:8.3f}  {hexes:<47}  8N1 |{as8:<16}|  7E1 |{as7:<16}| parity {par}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("port")
    ap.add_argument("--baud", type=int, default=1200, choices=sorted(BAUDS))
    ap.add_argument("--send", help="hex bytes to send once, e.g. '1B 52'")
    ap.add_argument("--seconds", type=float, default=0, help="stop after this long (default: until Ctrl-C)")
    ap.add_argument("--log", help="append every received byte to this file")
    args = ap.parse_args()

    fd = open_port(args.port, args.baud)
    log = open(args.log, "ab") if args.log else None
    print(f"{args.port} at {args.baud} 8N1; '!' in the parity column = not even parity "
          "(if every byte is '!', it isn't 7E1, or the polarity is wrong). Ctrl-C to stop.")
    time.sleep(2.0)  # an Uno/Nano resets when the port opens; let the bootloader finish
    termios.tcflush(fd, termios.TCIFLUSH)
    start = time.monotonic()
    if args.send:
        out = bytes.fromhex(args.send)
        os.write(fd, out)
        print(f"sent {out.hex(' ')}")
    total = 0
    try:
        while not args.seconds or time.monotonic() - start < args.seconds:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if not ready:
                continue
            time.sleep(0.05)  # gather a burst into one line
            data = os.read(fd, 4096)
            if data:
                total += len(data)
                show(data, time.monotonic() - start)
                if log:
                    log.write(data)
                    log.flush()
    except KeyboardInterrupt:
        pass
    finally:
        os.close(fd)
        if log:
            log.close()
    print(f"{total} bytes received")


if __name__ == "__main__":
    main()
