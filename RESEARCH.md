# Kobby pager: research notes

Started 2026-12-04. The transmitter itself is described in [README.md](README.md), and the pager's memory map in
[docs/NEC_PA3E6-1B_CODEPLUG.md](docs/NEC_PA3E6-1B_CODEPLUG.md).

## The device
| Label | Value | Meaning |
|---|---|---|
| Model | NEC PA3E6-1B / EM9000, made in Japan, DGPT approved | NEC ERMES receiver ("EM" = ERMES) |
| Freq | 169.425–169.800 MHz | All 16 ERMES channels (fn = 169.400 + n·0.025 MHz, n = 1..16) |
| Service client | 01 30 60 10 10 | Infomobile customer service |
| Red/white sticker | `00275D*` | **Local address in hex** (22 bits) |
| Engraved label | `C000629D` | Same address: `000629` = Initial Address in decimal, `D` = batch (hex). `C` unknown (maybe FSN 12, unconfirmed) |
| Barcode | `*60601557 4R*` | Probably the serial number (doesn't match Kobby's 06 06 4x / 06 51 / 06 69 number blocks) |

The two labels agree, since 0x275 = 629. So:
- **Local address** = `0x00275D` = `0000000010011101011101` (22 bits)
- **Initial Address (IA)** = 629 = `000000001001110101` (18 bits)
- **Batch** = 0xD = 13 = **batch "N"** (A=0 … P=15). The "D" on the sticker is hex for batch 13, not batch letter D.
- **IA codeword** after BCH(30,18): `000000001001110101 001110100110` (0x2753A6)

## Operator / history
- Kobby = **Infomobile**, a Bouygues subsidiary. Technical opening 29 Sep 1994, commercial launch Oct 1994 (Île-de-France), then Lille (Mar 1995) and Lyon (Jun 1995). It had about 244k subscribers in Jan 2000.
- The network shrank to IDF and Lyon in 2003. **Shutdown: 30 June 2005.** No ERMES network has been on air in France since then, so the only signal this pager will ever hear is yours.
- Protocol: **ERMES** (ETSI ETS 300 133). Some sources say Kobby later moved to FLEX, but this unit is ERMES.

## ERMES air interface (ETS 300 133-4, edition 2, Nov 1997)
**Modulation**
- 4-PAM/FM (4-FSK), **3125 baud, 6250 bit/s**, 25 kHz channels.
- Symbol map (Gray), MSB pair first:

| Symbol | Frequency offset |
|---|---|
| `10` | +4687.5 Hz |
| `11` | +1562.5 Hz |
| `01` | −1562.5 Hz |
| `00` | −4687.5 Hz |

- Premodulation filter: approximately a 10th-order Bessel low-pass with a 3 dB point at 3.9 kHz.

**Timing (UTC aligned)**
- Sequence = 60 min = 60 cycles (cycle number = minute).
- Cycle = 1 min = 5 subsequences of 12 s (SSN 0–4).
- Subsequence = 16 batches A–P = **2500 codewords = 75 000 bits**.
- Batches A–O are 154 codewords long; batch P is 190.
- On channel 1 the batch order is A, B, C, …, P. Other channels are shifted by one batch per channel step (see Fig. 3 in the spec) so that pagers can scan channels.
- On channel 1, batch N starts 13 × 154 × 30 / 6250 = **9.6096 s** into each subsequence.

**Batch layout:** `PR | SYN | SI | SSI | I×IA (descending) | J×APT | K×codeblocks(9 cw, interleaved)`

| Word | Value |
|---|---|
| Preamble (30 b, raw) | `00 10 00 10 00 10 00 10 00 10 00 10 00 10 00` |
| Sync SW1 (30 b, raw) | `10 00 10 10 00 10 00 00 10 10 00 00 10 10 10` |
| APT (30 b) | `10 01 00 11 10 00 01 10 00 10 00 11 10 01 00` |
| Message delimiter (30 b) | `11 01 01 01 11 10 01 11 11 10 11 10 11 10 11` |

- **J** = 9 − ((4 + I) mod 9), with at least 5 APTs when I = 0.
- **SI** (36 bits = 2 codewords): country 7 | operator 3 | PA code 6 | ETI 1 | BAI 1 ‖ FSI 5 | cycle 6 | SSN 3 | batch 4.
- **SSI** (18 b): SSIT 4 | SSIF 14. Cycle SSIT 0..12 across batches.
  - SSIT 0000 = zone 3 | hour 5 | date 5 | rsvd.
  - SSIT 0001 = weekday 3 | month 4 | year 7 (0 = 1990).
  - SSIT 0010 = IVR1 version (02.01).
- **FEC:** shortened cyclic BCH(30,18), g(x) = x¹²+x¹¹+x⁹+x⁷+x⁶+x³+x²+1 (0x1ACD). It applies to SI, address and message codewords; the preamble and sync words are sent raw. Verified against the spec's test vectors.
- **Interleave:** message partition only. Each block of 9 codewords is sent column-wise (bit 29 of cw1..cw9, then bit 28, …).
- **Message header (36 b):** local address 22 | msg number 5 (first = 00001; increment it, or the pager reports a missed message) | external bit 1 | AII 1 | VIF 7.
  - VIF with AII = 0: rsvd 1 | category 2 (00 tone, 01 numeric, 10 alpha, 11 data) | UMI (urgent) 1 | alert type 3.
- **Numeric:** 4 bits per digit (0–9, `/`, space, `U`, `-`, `.`, `%`); pad with spaces.
- **Alpha:** 7 bits per character, ERMES table B.3. It is effectively the same as the later **GSM 03.38 default alphabet** (@ = 0x00, £, $, ¥, è, é, …, A = 0x41).
  - End with EOM = `0010001` (0x11), then repeat EOM to fill the codeword.
  - The spec says MSB first; verify the character bit order on the device, since some decoders bit-reverse it.
- **Battery saving defaults:** SM = 11111 (all subsequences), HNL = 000 (all cycles), ENL = 010. Kobby may have remote-programmed other values, so to be safe page in every subsequence for a couple of minutes.

**Network identity the pager checks**
- OPID = zone 3 b + country 7 b + operator 3 b.
- France = E.212 MCC 208, so **zone 2 (`010`) and country 08 (`0001000`)**.
- **Infomobile's 3-bit operator code is unknown.** Brute-force 0–7: there are only 8 values.
- The pager may also restrict which PA codes (0–63) it accepts. Kobby areas were IDF, Lille and Lyon; the values are unknown.
- **FSI** = 30 (single-channel network), which every FSN accepts.

## How to transmit to it
No public ERMES *encoder* existed. Searches only turn up decoders: PDW (Windows), a partial pdw-linux, and OnAir. The
F4GMU blog comments note the same gap for Tam-Tam pagers. This repo writes one from the spec:
- `ermes/`: BCH, framing, interleaving, 4-FSK modulation, and a reference receiver.
- `tools/kobby_tx.py`: streams to `hackrf_transfer` or writes IQ files for the PortaPack.
- Loopback tests prove the transmitter and receiver agree. They cannot prove the spec was read correctly; only the pager
  (or PDW) can.

Remaining unknowns, roughly in the order to try them:
1. **Operator code** (3 bits). Use `kobby_tx.py sweep`. Each message text names the code it was sent with.
2. **Character bit order.** If the pager beeps but shows garbage, add `--lsb-chars`.
3. **Home channel lock.** If nothing on channel 1 works, try other `--channel` values. The pager may be locked to `HOC` (codeplug 0x11).
4. **Receiving inhibition.** Kobby may have disabled the pager over the air (see the codeplug doc).
5. **Paging area.** Probably ignored, since `HOMPA` defaults to No. Otherwise sweep with `--pas 0-63`.

The surest way to remove guesses 1, 3, 4 and 5 is to read the codeplug through the battery-compartment programming port.

**Legal note:** 169.4–169.8125 MHz is now SRD spectrum in Europe (metering, social alarms, hearing aids). Keep it
conducted or at microwatt level, and use the HackRF's minimum TX gain plus attenuation.

## "Hacks" / hidden features
- **Over-the-air remote programming (in the spec).** AII = 1, AIT = 010, then an AIN:
  - `0001` adds an extra RIC (Initial Address).
  - `0010` adds paging areas. F = 10 restores the default, which means **accept all PA 0–63** and is useful to remove Kobby's regional lock.
  - `0100` adds an associated operator identity (a second "home" network).
  - `1000` / `0111` set the subsequence mask and HNL/ENL battery-saving cycles.
  - The basic RIC is write-protected. This only works if NEC implemented the optional feature.
- **Set the pager's clock and date** from your transmitter via SSIT 0000/0001. This works even without sending a message.
- **Group / broadcast calls** via a Common Temporary Address (18 ones + 4-bit pointer).
- **NEC programming software exists.** UCP v6.71 is in moto-ng/nec671. Its `ERM1BV3.ROM` is the PA3E6-1B codeplug map,
  now decoded: see [docs/NEC_PA3E6-1B_CODEPLUG.md](docs/NEC_PA3E6-1B_CODEPLUG.md). It shows where the operator code,
  home channel, power-on message and password live, plus programmable extras such as a clock on the standby screen.
- **Factory test mode exists.** ETS 300 133-5 §4.1 requires a test mode that keeps the receiver continuously decoding. The entry method for NEC models is not documented online.
  - Try inserting the battery while holding M, ▲, ▼, M+▲, M+▼, or ▲+▼.
  - Also try long-pressing M+▲+▼ when powered on.
  - These are low-risk guesses, not documented sequences.
- **Codeplug readout.** It goes through NEC's EZ2870 box: 1200 bit/s 7E1 on the PC side, programming port in the battery
  compartment, three beeps when it connects. Reading it gives the real operator code directly. The box-to-pager protocol is
  still undocumented.

## Sources
- ETSI ETS 300 133-1..5 (2nd ed. 1997) and ETR 050, free downloads from etsi.org. Copies are in the session scratchpad.
- https://www.histelfrance.fr/radiomessageriesunilaterales/ (Kobby dates and number blocks)
- https://fr.wikipedia.org/wiki/Infomobile , https://en.wikipedia.org/wiki/ERMES
- https://www.arcep.fr/ (subscriber statistics, 1999–2001)
- http://f4gmu.blogspot.com/2015/12/hackrf-emetteur-pocsag.html (HackRF POCSAG; no ERMES encoder found)
- https://klaphek.net/nr4/ermes.html (Dutch ERMES overview)
- https://github.com/ScottDeLacy/pdw-linux , https://github.com/adswill/OnAir (decoders)
