#!/usr/bin/env python3
"""Relay between DOSBox-X's nullmodem COM1 and the pager bridge, logging every byte.

    tools/run_ucp.sh ~/Documents/tatoo_prog/nec671 proxy   # DOSBox-X listens on TCP 7000
    tools/ucp_proxy.py /dev/ttyACM0 --log ucp_session.log  # in a second terminal

Why: with directserial, DOSBox-X shows the program the real port's modem lines;
the Arduino has no CTS/DSR/DCD, so a program that waits for them times out. Here
the relay tells DOSBox-X they are all on, and prints the conversation.

The pager link is 1200 7E1 (NEC's ROM map). The serial port runs 8N1 with the
same frame length: bytes from the program get even parity added as bit 7, bytes
from the pager get it checked and stripped.

DOSBox nullmodem framing (non-transparent): data 0xFF is sent as FF FF; FF xx
is a control-line change (bit 0 RTS->CTS, bit 1 DTR->DSR, bit 2 break).
"""

import argparse
import os
import select
import socket
import sys
import termios
import time


def open_serial(path: str, baud: int) -> int:
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[0] = a[1] = a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = a[5] = getattr(termios, f"B{baud}")
    a[6][termios.VMIN] = a[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return fd


def with_even_parity(b: int) -> int:
    b &= 0x7F
    return b | 0x80 if bin(b).count("1") % 2 else b


def parity_ok(b: int) -> bool:
    return bin(b).count("1") % 2 == 0


class Logger:
    def __init__(self, path, start):
        self.f = open(path, "a") if path else None
        self.start = start
        self.dir, self.buf, self.t = None, bytearray(), 0.0

    def add(self, direction: str, data: bytes, note: str = ""):
        if direction != self.dir or len(self.buf) >= 32:
            self.flush()
            self.dir, self.t = direction, time.monotonic() - self.start
        self.buf += data
        if note:
            self.flush()
            self.emit(f"{time.monotonic() - self.start:8.3f}  {direction}  {note}")
            self.dir = None  # restart the timestamp for the next bytes

    def flush(self):
        if self.buf:
            text = "".join(chr(c & 0x7F) if 32 <= (c & 0x7F) < 127 else "." for c in self.buf)
            self.emit(f"{self.t:8.3f}  {self.dir}  {self.buf.hex(' '):<96} |{text}|")
            self.buf = bytearray()

    def emit(self, line):
        print(line, flush=True)
        if self.f:
            self.f.write(line + "\n")
            self.f.flush()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("serial", help="e.g. /dev/ttyACM0")
    ap.add_argument("--baud", type=int, default=1200)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--tcp-port", type=int, default=7000)
    ap.add_argument("--raw", action="store_true", help="no 7E1 parity handling, pass bytes as they are")
    ap.add_argument("--log", help="append the conversation to this file")
    args = ap.parse_args()

    ser = open_serial(args.serial, args.baud)
    time.sleep(2.0)  # the Uno resets when its port opens
    termios.tcflush(ser, termios.TCIOFLUSH)
    print(f"{args.serial} open at {args.baud}; connecting to DOSBox-X on {args.host}:{args.tcp_port} ...", flush=True)
    while True:
        try:
            sock = socket.create_connection((args.host, args.tcp_port))
            break
        except OSError:
            time.sleep(1.0)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    sock.sendall(b"\xff\x03")  # CTS and DSR on (DCD follows the connection)
    log = Logger(args.log, time.monotonic())
    log.emit("connected. PC> = programmer to pager, <PGR = pager to programmer. Ctrl-C to stop.")

    pending_escape = False
    try:
        while True:
            ready, _, _ = select.select([sock, ser], [], [], 0.5)
            if not ready:
                log.flush()
                continue
            if sock in ready:
                data = sock.recv(4096)
                if not data:
                    log.flush()
                    log.emit("DOSBox-X closed the connection")
                    break
                out = bytearray()
                for b in data:
                    if pending_escape:
                        pending_escape = False
                        if b == 0xFF:
                            out.append(b)
                        else:
                            log.add("PC>  ", b"", f"lines: RTS {'on' if b & 1 else 'off'}, DTR {'on' if b & 2 else 'off'}"
                                    + (", BREAK" if b & 4 else ""))
                        continue
                    if b == 0xFF:
                        pending_escape = True
                        continue
                    out.append(b)
                if out:
                    log.add("PC>  ", bytes(out))
                    os.write(ser, bytes(out) if args.raw else bytes(with_even_parity(b) for b in out))
            if ser in ready:
                data = os.read(ser, 4096)
                if data:
                    bad = [b for b in data if not parity_ok(b)]
                    log.add("<PGR ", data, f"{len(bad)} parity error(s)" if bad and not args.raw else "")
                    back = data if args.raw else bytes(b & 0x7F for b in data)
                    sock.sendall(back.replace(b"\xff", b"\xff\xff"))
    except KeyboardInterrupt:
        pass
    finally:
        log.flush()
        sock.close()
        os.close(ser)


if __name__ == "__main__":
    main()
