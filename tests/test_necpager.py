"""Pager programmer: ROM-map parsing, field encoding, and the serial protocol
against a simulated pager. NEC's own .ROM file is not in the repository; the
tests that need it run only when $NEC_ROM points at ERM1BV3.ROM."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from necpager import app, cipher, link, rommap  # noqa: E402
from necpager.fakepager import FakePager  # noqa: E402

# A small map in NEC's format, written for these tests.
SAMPLE = """\
[MODEL_NAME]
\tTEST-1\t, 'q'
[PROTOCOL]
\tbit_rate\t: 1200
\tparity\t\t: even
[ROM_MAP]
0x01 : NSP(N),       ,       ,       ,       , MFRQ  , FRQ1  , FRQ0
0x05 :       ,       ,       ,       , TMDSP ,       ,       ,
0x0B , : SOH
0x10 :       ,       ,       ,       , SYK3  , SYK2  , SYK1  , SYK0
0x1C , 0x1F : ADDRESS1
0x3A,0x3D: PASSWORD
0x40,0x4F: PREFORM00
[ADDRESS]
ADDRESS1 : "1st ADDRESS" , address , ADDRESS1
\tDATA : 000000 , 3FFFFF
\tEND
[SYSTEM_FUNCTION]
;@W3  "Function Parameters Set"
FRQ   : "ALERT TONE FREQUENCY" \t, gbit , FRQ1 , FRQ0
        "1.4kHz"\t: 0 , 0
        "2.1kHz"\t: 0 , 1
        "2.7kHz"\t: 1 , 0
        "3.1kHz"\t: 0 , 1
\tDEFAULT : 1 , 0
\tEND
TMDSP : "CLOCK INDICATION" , 1bit
;\t"None(STD)"\t: 0
;\t"Provided"\t: 1
\tDEFAULT : 0
\tEND
SYK   : "SYNCHRONIZATION RECOVERY" , nbit , SYK0 , SYK3
\tDATA : 1 , 15
\t"Off(0)" : 0 , 0
\tDEFAULT : 5
\tEND
SOH   : "RIH Code SOH" , 1byte
\tDATA : 0x00 , 0x1F
\tDEFAULT : 0x0D
\tEND
[PREFORM_MESSAGE]
;@W6  "Programmable Preform MSG Edit"
PREFORM00 : "POWER ON MESSAGE" , nbyte-null
\tDATA : 0x20 , 0x7F
\tEND
[PASSWORD]
PASSWORD : "PASSWORD" , nbyte
\t"Set four characters" : 0x20 , 0x7F
\tEND
"""


class RomMapTest(unittest.TestCase):
    def setUp(self):
        self.rm = rommap.parse(SAMPLE)

    def test_header(self):
        self.assertEqual((self.rm.model, self.rm.entry_code), ("TEST-1", "q"))
        self.assertEqual(self.rm.protocol["parity"], "even")
        self.assertEqual([f.name for f in self.rm.fields],
                         ["ADDRESS1", "FRQ", "TMDSP", "SYK", "SOH", "PREFORM00", "PASSWORD"])

    def test_bits_and_bytes(self):
        img = self.rm.defaults()
        f = self.rm.by_name
        self.assertEqual(f["FRQ"].get(img), (1, 0))
        self.assertEqual(f["FRQ"].label_of((1, 1)), "3.1kHz")  # NEC's typo corrected
        f["TMDSP"].set(img, 1)
        self.assertEqual(img[0x05], 0x08)
        self.assertEqual([o.label for o in f["TMDSP"].options], ["None(STD)", "Provided"])
        f["SYK"].set(img, 9)
        self.assertEqual(img[0x10] & 0x0F, 9)
        self.assertEqual(f["SYK"].validate(0), None)  # labelled value outside DATA
        self.assertIsNotNone(f["SYK"].validate(16))
        f["ADDRESS1"].set(img, 0x123456)
        self.assertEqual(img[0x1C:0x20], bytes([0, 0x12, 0x34, 0x56]))
        f["PREFORM00"].set(img, "HELLO")
        self.assertEqual(img[0x40:0x50], b"HELLO" + b"\xff" * 11)
        self.assertEqual(f["PREFORM00"].get(img), "HELLO")
        self.assertIsNotNone(f["PREFORM00"].validate("caf\xe9"))
        self.assertEqual(f["SOH"].get(img), 0x0D)

    def test_writable_areas(self):
        self.assertTrue(self.rm.by_name["SOH"].writable)
        self.assertFalse(self.rm.by_name["PASSWORD"].writable)
        old = self.rm.defaults()
        new = bytearray(old)
        self.rm.by_name["PASSWORD"].set(new, "1234")
        with self.assertRaises(ValueError):
            app.check_writable(self.rm, old, new)

    def test_checksum(self):
        img = bytearray(range(0xF0))
        self.assertTrue(rommap.checksum_ok(rommap.with_checksum(img)))


class CipherTest(unittest.TestCase):
    def test_round_trip(self):
        text = "SYK   : 5\r\nPREFORM00 : 'p'\r\n"
        self.assertEqual(cipher.decode(cipher.encode(text)), text)


class LinkTest(unittest.TestCase):
    def setUp(self):
        self.rm = rommap.parse(SAMPLE)
        img = self.rm.defaults()
        self.rm.by_name["ADDRESS1"].set(img, 0x0ABCD3)
        img[0x2C:0x40] = bytes(range(0x2C, 0x40))
        self.img = rommap.with_checksum(img)
        self.pager = FakePager(self.img, entry_code="q")
        self.link = link.PagerLink(self.pager.path, log=lambda m: None)

    def tearDown(self):
        self.link.close()
        self.pager.close()

    def test_hex_record(self):
        rec = link.hex_record(0x40, bytes([0x8A, 0x8A]))
        self.assertEqual(rec, b":020040008A8AAA")
        self.assertEqual(link.parse_hex_lines(b"\x06" + rec + b"\r\n"), {0x40: 0x20, 0x41: 0x20})

    def test_wrong_model(self):
        with self.assertRaises(link.PagerError):
            self.link.connect("p")

    def test_read_edit_write(self):
        self.link.connect("q")
        now = self.link.read_all()
        self.assertEqual(now, self.img)
        new = bytearray(now)
        self.rm.by_name["TMDSP"].set(new, 1)
        self.rm.by_name["PREFORM00"].set(new, "BONJOUR")
        areas = app.write_pager(self.link, self.rm, now, new)
        self.assertEqual([a[0] for a in areas], ["E", "G"])
        self.assertEqual(self.rm.by_name["TMDSP"].get(self.pager.mem), 1)
        self.assertEqual(self.rm.by_name["PREFORM00"].get(self.pager.mem), "BONJOUR")
        self.assertTrue(rommap.checksum_ok(self.pager.mem))
        self.assertEqual(self.pager.mem[0x2C:0x40], self.img[0x2C:0x40])

    def test_only_changed_area_written(self):
        self.link.connect("q")
        now = self.link.read_all()
        new = bytearray(now)
        self.rm.by_name["PREFORM00"].set(new, "HI")
        app.write_pager(self.link, self.rm, now, new)
        self.assertEqual([c for c, _ in self.pager.writes], ["G"])

    def test_pager_off(self):
        self.pager.programming = False
        with self.assertRaises(link.PagerError):
            self.link.connect("q", tries=1)


@unittest.skipUnless(os.path.isfile(os.environ.get("NEC_ROM", "")), "set NEC_ROM to ERM1BV3.ROM")
class RealMapTest(unittest.TestCase):
    def test_erm1bv3(self):
        rm = rommap.load(os.environ["NEC_ROM"])
        self.assertEqual((rm.model, rm.entry_code), ("PA3E6-1B", "p"))
        self.assertEqual(len(rm.fields), 88)
        img = rm.defaults()
        for f in rm.fields:
            self.assertIsNone(f.validate(f.get(img)) if f.default is not None else None, f.name)


if __name__ == "__main__":
    unittest.main()
