"""Serial protocol of the NEC pager programming port (as used by UCP v6.71).

Learned from the UCPV671.EXE disassembly and logged sessions with a PA3E6-1B:

    PC  02 (STX)      pager 06 (ACK)          a garbled STX gets 15 (NAK)
    PC  'A'           pager entry code        'p' for the PA3E6-1B
    PC  entry code    pager 06
    PC  read cmd      pager 06, Intel HEX lines (data XOR 0xAA), ':00000001FF'
    PC  write cmd     pager 06; PC sends Intel HEX lines (data XOR 0xAA, 50 ms
                      after each), ':00000001FF', waits 1 s; pager 06

Read commands: D (0x00-0x3F), H (0x40-0xEF), F (function area, for verifying).
Write commands: E (function area 0x00-0x2B, last byte a checksum), G (0x40-0xEF).

The line is 1200 bit/s 7E1. Through the Arduino bridge it is 8N1 with the same
frame, so this module adds even parity as bit 7 when sending and checks and
strips it when receiving.
"""

import os
import select
import termios
import time

STX, ACK, NAK = 0x02, 0x06, 0x15
XOR = 0xAA
RECORD_BYTES = 16
RECORD_DELAY = 0.05
EOF_RECORD = b":00000001FF"


class PagerError(Exception):
    pass


def with_parity(b: int) -> int:
    b &= 0x7F
    return b | 0x80 if bin(b).count("1") % 2 else b


def hex_record(address: int, data: bytes) -> bytes:
    body = bytes([len(data), address >> 8 & 0xFF, address & 0xFF, 0]) + data
    return b":" + body.hex().upper().encode() + bytes([-sum(body) & 0xFF]).hex().upper().encode()


def parse_hex_lines(text: bytes) -> dict:
    """{address: byte} from Intel HEX text, data un-XORed. Raises on a bad line checksum."""
    mem = {}
    for line in text.replace(b"\r", b"\n").split(b"\n"):
        if b":" not in line:
            continue
        line = line[line.index(b":"):].strip()  # an ACK or other byte may precede the record
        rec = bytes.fromhex(line[1:].decode())
        if sum(rec) & 0xFF:
            raise PagerError(f"bad checksum in line {line.decode()}")
        n, addr, kind = rec[0], rec[1] << 8 | rec[2], rec[3]
        if kind == 1:
            break
        for i, b in enumerate(rec[4:4 + n]):
            mem[addr + i] = b ^ XOR
    return mem


class PagerLink:
    """One open serial port to the bridge. Methods block; run them off the GUI thread."""

    def __init__(self, port: str, log=print, baud: int = 1200):
        self.port, self.log = port, log
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        a = termios.tcgetattr(self.fd)
        a[0] = a[1] = a[3] = 0
        a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
        a[4] = a[5] = getattr(termios, f"B{baud}")
        a[6][termios.VMIN] = a[6][termios.VTIME] = 0
        termios.tcsetattr(self.fd, termios.TCSANOW, a)
        self.connected = False
        self.pending = bytearray()

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    # --- bytes --------------------------------------------------------------------

    def settle(self, seconds: float = 2.0):
        """Opening the port resets an Uno; give its bootloader time, then drop any noise."""
        time.sleep(seconds)
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        self.pending = bytearray()

    def send(self, data: bytes):
        out = bytes(with_parity(b) for b in data)
        while out:
            try:
                n = os.write(self.fd, out)
                out = out[n:]
            except BlockingIOError:
                select.select([], [self.fd], [], 0.1)
        termios.tcdrain(self.fd)

    def flush_input(self):
        termios.tcflush(self.fd, termios.TCIFLUSH)
        self.pending = bytearray()

    def recv(self, timeout: float, until=None, count: int = None) -> bytes:
        """Bytes (parity stripped) up to `count` bytes or through `until`, or whatever
        arrived by the timeout. Bytes beyond that stay buffered for the next call."""
        end = time.monotonic() + timeout
        while True:
            if count is not None and len(self.pending) >= count:
                out, self.pending = bytes(self.pending[:count]), self.pending[count:]
                return out
            if until is not None and until in self.pending:
                cut = self.pending.index(until) + len(until)
                out, self.pending = bytes(self.pending[:cut]), self.pending[cut:]
                return out
            left = end - time.monotonic()
            if left <= 0:
                out, self.pending = bytes(self.pending), bytearray()
                return out
            r, _, _ = select.select([self.fd], [], [], min(left, 0.05))
            if not r:
                continue
            try:
                chunk = os.read(self.fd, 4096)
            except BlockingIOError:
                continue
            for b in chunk:
                if bin(b).count("1") % 2:
                    raise PagerError(f"parity error on byte 0x{b:02X} (wrong polarity or speed?)")
                self.pending.append(b & 0x7F)

    def command(self, cmd: bytes, timeout: float = 2.0) -> int:
        self.flush_input()
        self.send(cmd)
        got = self.recv(timeout, count=1)
        if not got:
            raise PagerError(f"no answer to {cmd!r} (pager not in programming mode? wiring?)")
        return got[0]

    # --- protocol -----------------------------------------------------------------

    def connect(self, entry_code: str, tries: int = 3) -> str:
        """STX/ACK, then the model check. Returns the pager's entry code."""
        reply = None
        for attempt in range(tries):
            try:
                reply = self.command(bytes([STX]), 1.5)
            except PagerError:
                reply = None
            if reply == ACK:
                break
            self.log(f"STX attempt {attempt + 1}: " + ("no answer" if reply is None else f"got 0x{reply:02X}"))
            time.sleep(1.0)
        if reply != ACK:
            raise PagerError("the pager did not acknowledge STX: switch it on with the cable attached "
                             "(three beeps), after opening the port")
        time.sleep(0.2)
        code = chr(self.command(b"A"))
        if code != entry_code:
            raise PagerError(f"pager entry code is {code!r}, the ROM map expects {entry_code!r}: wrong .ROM file?")
        if self.command(code.encode()) != ACK:
            raise PagerError("pager did not accept its entry code")
        self.connected = True
        self.log(f"connected (entry code {code!r})")
        return code

    def read(self, cmd: str, timeout: float = 20.0) -> dict:
        if self.command(cmd.encode()) != ACK:
            raise PagerError(f"pager refused read command {cmd!r}")
        text = self.recv(timeout, until=EOF_RECORD)
        if EOF_RECORD not in text:
            raise PagerError(f"read {cmd!r} timed out after {len(text)} bytes")
        text += self.recv(0.3)  # trailing CR LF
        mem = parse_hex_lines(text)
        self.log(f"read {cmd!r}: {len(mem)} bytes" + (f" at 0x{min(mem):02X}-0x{max(mem):02X}" if mem else ""))
        return mem

    def read_all(self) -> bytearray:
        mem = {}
        for cmd in ("D", "H"):
            mem.update(self.read(cmd))
        missing = [a for a in range(0xF0) if a not in mem]
        if missing:
            raise PagerError(f"read is missing {len(missing)} bytes, first at 0x{missing[0]:02X}")
        return bytearray(mem[a] for a in range(0xF0))

    def write(self, cmd: str, img: bytes, first: int, last: int, progress=None):
        """Send img[first..last] (plain bytes; XORed here) with write command cmd."""
        if self.command(cmd.encode()) != ACK:
            raise PagerError(f"pager refused write command {cmd!r}")
        time.sleep(0.2)
        addr = first
        while addr <= last:
            n = min(RECORD_BYTES, last - addr + 1)
            data = bytes(b ^ XOR for b in img[addr:addr + n])
            self.send(hex_record(addr, data) + b"\r\n")
            time.sleep(RECORD_DELAY)
            addr += n
            if progress:
                progress(addr - first, last - first + 1)
        self.flush_input()
        self.send(EOF_RECORD + b"\r\n")
        got = self.recv(3.0, count=1)
        if got[:1] != bytes([ACK]):
            raise PagerError(f"write {cmd!r}: pager did not confirm ({got.hex() or 'no answer'})")
        self.log(f"wrote {cmd!r}: 0x{first:02X}-0x{last:02X}")

    def write_and_verify(self, area, img: bytes, progress=None):
        cmd, verify, first, last = area
        self.write(cmd, img, first, last, progress)
        time.sleep(0.3)
        back = self.read(verify)
        diff = [a for a in range(first, last + 1) if a in back and back[a] != img[a]]
        covered = [a for a in range(first, last + 1) if a in back]
        if not covered:
            back = self.read("D" if first < 0x40 else "H")
            diff = [a for a in range(first, last + 1) if back.get(a) != img[a]]
        if diff:
            raise PagerError(f"verify failed at {len(diff)} byte(s), first 0x{diff[0]:02X}")
        self.log(f"verified 0x{first:02X}-0x{last:02X}")
