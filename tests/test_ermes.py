import datetime
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ermes import bch, charset, modem, protocol as P, rx  # noqa: E402

KOBBY = 0x00275D  # any address; batch N exercises a late slot
WHEN = datetime.datetime(2026, 12, 4, 19, 30)


class TestBCH(unittest.TestCase):
    def test_spec_vectors(self):
        # ETS 300 133-4 clause 6
        self.assertEqual(bch.encode(1), 0b000000000000000001_101011001101)
        self.assertEqual(bch.encode(0x3FFFF), 0b111111111111111111_110001001011)

    def test_corrects_two_errors(self):
        rng = np.random.default_rng(1)
        for _ in range(500):
            info = int(rng.integers(0, 1 << 18))
            cw = bch.encode(info)
            i, j = rng.choice(30, size=2, replace=False)
            got, n = bch.decode(cw ^ (1 << int(i)) ^ (1 << int(j)))
            self.assertEqual((got, n), (info, 2))

    def test_raw_words_far_from_code(self):
        for w in (P.APT, P.DELIMITER):
            self.assertEqual(bch.decode(w), (None, -1))


class TestCharset(unittest.TestCase):
    def test_alpha_roundtrip(self):
        text = "Salut! Ça marche? 42 €"
        codes = charset.encode_alpha(text)
        self.assertNotIn(charset.EOM, codes)
        self.assertEqual(charset.decode_alpha(codes), "Salut! Ca marche? 42 E")

    def test_accents_supported(self):
        self.assertEqual(charset.decode_alpha(charset.encode_alpha("éèàù")), "éèàù")

    def test_numeric(self):
        self.assertEqual(charset.decode_numeric(charset.encode_numeric("01 23-45.6U")), "01 23-45.6U")
        with self.assertRaises(ValueError):
            charset.encode_numeric("abc")


class TestFraming(unittest.TestCase):
    def setUp(self):
        self.net = P.Network(operator=3, paging_area=5)

    def test_address_split(self):
        page = P.Page(KOBBY, "x")
        self.assertEqual(page.initial_address, 629)
        self.assertEqual(P.BATCH_LETTERS[page.batch], "N")

    def test_channel_shift_matches_figure3(self):
        # batch A is the 1st slot on channel 1, 16th on channel 2, 2nd on 3, 15th on 4
        self.assertEqual(P.slot_of_batch(1, 0), 0)
        self.assertEqual(P.slot_of_batch(2, 0), 15)
        self.assertEqual(P.slot_of_batch(3, 0), 1)
        self.assertEqual(P.slot_of_batch(4, 0), 14)
        self.assertEqual(sorted(P.CHANNEL_SHIFT.values()), list(range(16)))

    def test_subsequence_length(self):
        for channel in (1, 2, 9):
            bits = P.build_subsequence(self.net, 7, 2, channel, [P.Page(KOBBY, "hello")], WHEN)
            self.assertEqual(len(bits), P.BITS_PER_SUBSEQUENCE)
        self.assertEqual(P.BITS_PER_SUBSEQUENCE / P.BIT_RATE, 12.0)

    def test_apt_count(self):
        # Table 1 note 1 and the spec's typical values
        for i, j in ((0, 5), (4, 1), (5, 9), (139, 1)):
            self.assertEqual(P.CODEBLOCK - (4 + i) % P.CODEBLOCK, j)

    def test_system_information(self):
        si1, si2 = P.system_information(self.net, 59, 4, 13)
        self.assertEqual(si1 >> 11, 8)
        self.assertEqual(si1 >> 8 & 7, 3)
        self.assertEqual(si1 >> 2 & 63, 5)
        self.assertEqual(si2, 30 << 13 | 59 << 7 | 4 << 4 | 13)

    def test_ssi_cycles_through_all_types_in_own_batch(self):
        slot = P.slot_of_batch(1, 13)
        seen = {P.ssit_for(c, s, slot) for c in range(60) for s in range(5)}
        self.assertEqual(seen, set(range(13)))

    def test_ssi_time_mode_sends_zone_every_other_subsequence(self):
        net = P.Network(ssi_mode="time")
        seen = []
        for ssn in range(5):
            bits = P.build_batch(net, 53, ssn, 13, 1, [], WHEN)
            word = int("".join(map(str, bits[120:150])), 2)
            seen.append(bch.decode(word)[0] >> 14)
        self.assertEqual(seen, [1, 0, 1, 0, 1])  # cycle 53: 53*5 is odd

    def test_message_too_long(self):
        with self.assertRaises(P.MessageTooLong):
            P.build_subsequence(self.net, 0, 0, 1, [P.Page(KOBBY, "x" * 400)], WHEN)

    def test_max_length_fits(self):
        slot = P.slot_of_batch(1, KOBBY & 0xF)
        room = P.max_message_codewords(slot) - 2  # minus the 2 header codewords
        chars = room * 18 // 7 - 1  # minus EOM
        P.build_subsequence(self.net, 0, 0, 1, [P.Page(KOBBY, "y" * chars)], WHEN)

    def test_timing(self):
        t = datetime.datetime(2026, 12, 4, 18, 37, 25, tzinfo=datetime.timezone.utc).timestamp()
        cycle, ssn, start = P.subsequence_at(t)
        self.assertEqual((cycle, ssn), (37, 2))
        self.assertEqual(start % 12, 0)
        self.assertEqual(P.next_subsequence_start(t) - start, 12)


class TestLoopback(unittest.TestCase):
    """Transmit -> (noise) -> receive with the reference receiver."""

    def run_loop(self, pages, channel=1, sample_rate=200e3, if_offset=0.0, snr_db=None, lsb=False):
        net = P.Network(operator=5, paging_area=9)
        bits = P.build_subsequence(net, 41, 3, channel, pages, WHEN)
        mod = modem.Modulator(sample_rate, if_offset)
        iq = np.concatenate(list(mod.modulate_chunks(bits)))
        if snr_db is not None:
            rng = np.random.default_rng(7)
            sigma = 10 ** (-snr_db / 20) / np.sqrt(2)
            iq = iq + (rng.normal(0, sigma, iq.size) + 1j * rng.normal(0, sigma, iq.size)).astype(np.complex64)
        freq = modem.discriminate(iq, sample_rate, if_offset)
        return rx.decode(freq, channel, lsb_first_chars=lsb)

    def test_clean(self):
        page = P.Page(KOBBY, "Bonjour Kobby! éàù 0123", number=7)
        batches = self.run_loop([page])
        self.assertEqual(len(batches), 16)
        self.assertEqual([b.batch for b in batches], list(range(16)))
        self.assertTrue(all(b.operator == 5 and b.paging_area == 9 and b.country == 8 for b in batches))
        self.assertTrue(all((b.cycle, b.ssn) == (41, 3) for b in batches))
        n = batches[13]
        self.assertEqual(n.initial_addresses, [629])
        self.assertEqual(len(n.messages), 1)
        msg = n.messages[0]
        self.assertEqual((msg.address, msg.number, msg.category), (KOBBY, 7, "alpha"))
        self.assertEqual(msg.text, page.text)
        self.assertEqual(sum(len(b.messages) for b in batches), 1)

    def test_noisy_if_offset_other_channel(self):
        pages = [P.Page(KOBBY, "noise test"), P.Page(0x00ABCD, "12-34", category="numeric")]
        batches = self.run_loop(pages, channel=6, sample_rate=1e6, if_offset=150e3, snr_db=12)
        msgs = {m.address: m for b in batches for m in b.messages}
        self.assertEqual(msgs[KOBBY].text, "noise test")
        self.assertEqual(msgs[0x00ABCD].text, "12-34")

    def test_lsb_first_option(self):
        batches = self.run_loop([P.Page(KOBBY, "LSB", lsb_first_chars=True)], lsb=True)
        self.assertEqual(batches[13].messages[0].text, "LSB")

    def test_occupied_bandwidth_fits_channel(self):
        bits = P.build_subsequence(P.Network(), 0, 0, 1, [P.Page(KOBBY, "x" * 50)], WHEN)
        iq = modem.Modulator(200e3).modulate(bits)
        spec = np.abs(np.fft.fftshift(np.fft.fft(iq))) ** 2
        f = np.fft.fftshift(np.fft.fftfreq(iq.size, 1 / 200e3))
        c = np.cumsum(spec) / spec.sum()
        self.assertLess(f[np.searchsorted(c, 0.995)] - f[np.searchsorted(c, 0.005)], 12.5e3)  # 99 % within 12.5 kHz
        self.assertLess(spec[np.abs(f) > 12.5e3].sum() / spec.sum(), 1e-4)  # < -40 dB outside the 25 kHz channel

    def test_all_channels_at_once(self):
        """16 channels in one stream: each decodes on its own, with its own batch shift."""
        fs, if_offset = 2e6, 300e3
        channels = list(range(1, 17))
        centre = (P.channel_frequency(1) + P.channel_frequency(16)) / 2
        offsets = [P.channel_frequency(c) - centre for c in channels]
        net = P.Network(operator=4)
        page = P.Page(KOBBY, "all channels")
        bits = [P.build_subsequence(net, 21, 1, ch, [page], WHEN) for ch in channels]
        mod = modem.MultiModulator(offsets, fs, if_offset)
        iq = np.concatenate(list(mod.modulate_chunks(bits)))
        self.assertLess(np.mean(np.abs(iq) > 1.0), 1e-3)  # rare clipping only
        for ch in (1, 2, 8, 9, 16):
            freq = modem.discriminate(iq, fs, if_offset + offsets[ch - 1])
            batches = rx.decode(freq, ch)
            self.assertEqual(len(batches), 16, f"channel {ch}")
            msgs = [m for b in batches for m in b.messages]
            self.assertEqual([m.text for m in msgs], ["all channels"], f"channel {ch}")
            n = next(b for b in batches if b.batch == 13)
            expected = P.slot_offset_seconds(P.slot_of_batch(ch, 13))
            self.assertAlmostEqual(n.start / modem.INTERMEDIATE_RATE, expected, delta=0.002)

    def test_phase_continuity_between_chunks(self):
        mod = modem.Modulator(200e3)
        bits = P.build_subsequence(P.Network(), 0, 0)
        iq = np.concatenate(list(mod.modulate_chunks(bits, chunk_symbols=777)))
        step = np.abs(np.angle(iq[1:] * np.conj(iq[:-1])))
        self.assertLess(step.max(), 2 * np.pi * 6000 / 200e3)


class TestAddresses(unittest.TestCase):
    def test_forms(self):
        for text in ("0x318E40", "3247680", "nec-C63900", "NEC-c63900", 0x318E40):
            self.assertEqual(P.parse_address(text), 0x318E40, text)
        self.assertEqual(P.address_text(0x318E40), "0x318E40 (NEC C63900), batch A")

    def test_refused(self):
        for bad in ("0x400000", "-1", "zz", "nec-C63901", "nec-1000000", "0x3FFFF5"):
            with self.assertRaises(ValueError, msg=bad):
                P.parse_address(bad)
        self.assertEqual(P.parse_address("0x3FFFF5", group_ok=True), 0x3FFFF5)  # a CTA

    def test_ric(self):
        # 3.1 Fig.1: zone 3, country 7, operator 3 | initial address 18, batch 4
        self.assertEqual(P.ric_bits(2, 1, 2, 0x318E40), "010 0000001 010 110001100011100100 0000")


class TestEditions(unittest.TestCase):
    """Edition 1 (1992) is the default; the edition 2 (1997) forms need a network version."""

    def test_network(self):
        P.Network().validate()  # edition 1, SSI 'time'
        self.assertEqual(P.Network().edition, 1)
        with self.assertRaises(ValueError):
            P.Network(ssi_mode="spec").validate()  # the 13-type cycle carries 0010
        with self.assertRaises(ValueError):
            P.Network(ssi_mode="spec", ssi_types=(0, 2)).validate()
        P.Network(ssi_mode="spec", ssi_types=(0, 1)).validate()
        net = P.Network(ssi_mode="spec", ivr1=(2, 1))
        net.validate()
        self.assertEqual(net.edition, 2)
        self.assertEqual(P.supplementary_information(net, 2, WHEN), 2 << 14 | 2 << 7 | 1)

    def test_pages(self):
        for bad in (dict(charset=5), dict(number=0)):
            with self.assertRaises(ValueError, msg=bad):
                P.Page(KOBBY, "x", **bad).validate()
            P.Page(KOBBY, "x", edition=2, **bad).validate()
        P.Page(P.GROUP_INITIAL_ADDRESS << 4 | 3, "x", number=0).validate()  # a group text: 0 in both
        for bad in (dict(charset=5, category="numeric", text="1"), dict(charset=3), dict(charset=31)):
            with self.assertRaises(ValueError, msg=bad):
                P.Page(KOBBY, **{"text": "x", "edition": 2, **bad}).validate()

    def test_cyrillic(self):
        text = "Привіт, Ґудзик! Їжак і Єнот 2026"
        codes = charset.encode_alpha(text, 5)
        self.assertEqual(charset.decode_alpha(codes, 5), text)
        # Table B.13: П 0x4F, р 0x70, Ґ 0x14, Ї 0x17, Є 0x16, і 0x19
        self.assertEqual(codes[:2], [0x4F, 0x70])
        self.assertEqual([codes[text.index(c)] for c in "ҐЇЄі"], [0x14, 0x17, 0x16, 0x19])


if __name__ == "__main__":
    unittest.main()
