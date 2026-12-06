"""A simulated PA3E6-1B programming port on a pseudo-terminal, for tests.

Behaves like the logged pager: 7E1 framing (parity in bit 7), STX -> ACK,
garbled STX -> NAK, 'A' -> entry code, D/F/H reads, E/G writes with the
checksum rule enforced on E.
"""

import os
import pty
import threading
import time

from .link import ACK, NAK, STX, XOR, hex_record, parse_hex_lines, with_parity


class FakePager:
    def __init__(self, image: bytes, entry_code: str = "p", in_programming_mode: bool = True):
        self.mem = bytearray(image)
        self.entry = entry_code
        self.programming = in_programming_mode
        self.master, self.slave = pty.openpty()
        self.path = os.ttyname(self.slave)
        self.writes = []  # (command, {addr: byte})
        self.stop = False
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def close(self):
        self.stop = True
        self.thread.join(1)
        os.close(self.master)
        os.close(self.slave)

    def _send(self, data: bytes):
        os.write(self.master, bytes(with_parity(b) for b in data))

    def _read_byte(self, timeout=None):
        import select
        r, _, _ = select.select([self.master], [], [], timeout)
        if not r:
            return None
        b = os.read(self.master, 1)[0]
        if bin(b).count("1") % 2:
            return -1  # parity error
        return b & 0x7F

    def _dump(self, first, last):
        self._send(bytes([ACK]))
        for addr in range(first, last + 1, 16):
            n = min(16, last + 1 - addr)
            self._send(hex_record(addr, bytes(b ^ XOR for b in self.mem[addr:addr + n])) + b"\r\n")
        self._send(b":00000001FF\r\n")

    def _receive_write(self, cmd):
        self._send(bytes([ACK]))
        text = bytearray()
        while not text.endswith(b":00000001FF\r\n"):
            b = self._read_byte(5)
            if b is None:
                return
            text.append(b)
        mem = parse_hex_lines(bytes(text))
        if cmd == "E":
            img = bytearray(self.mem)
            for a, v in mem.items():
                img[a] = v
            if sum(img[0x00:0x2C]) & 0xFF:
                self._send(bytes([NAK]))
                return
        for a, v in mem.items():
            self.mem[a] = v
        self.writes.append((cmd, mem))
        time.sleep(0.05)
        self._send(bytes([ACK]))

    def _run(self):
        state = "idle"
        while not self.stop:
            b = self._read_byte(0.1)
            if b is None or not self.programming:
                continue
            if b == -1:
                self._send(bytes([NAK]))
                continue
            if state == "idle":
                if b == STX:
                    self._send(bytes([ACK]))
                    state = "stx"
                continue
            c = chr(b)
            if state == "stx" and c == "A":
                self._send(self.entry.encode())
                state = "entry"
            elif state == "entry" and c == self.entry:
                self._send(bytes([ACK]))
                state = "ready"
            elif state == "ready" and c == "D":
                self._dump(0x00, 0x3F)
            elif state == "ready" and c == "F":
                self._dump(0x00, 0x2B)
            elif state == "ready" and c == "H":
                self._dump(0x40, 0xEF)
            elif state == "ready" and c in "EG":
                self._receive_write(c)
            elif b == STX:
                self._send(bytes([ACK]))
                state = "stx"
            else:
                self._send(bytes([NAK]))
