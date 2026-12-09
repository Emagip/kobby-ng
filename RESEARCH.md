# Research notes

The story of getting a 1990s Kobby pager to receive again: what was known, what was tried, what was found. The protocol
itself is explained in [docs/ERMES.md](docs/ERMES.md).

## The pager

**NEC PA3E6-1B** (EM9000), made in Japan, DGPT approved, sold as **Kobby** by Infomobile. An ERMES receiver for all
16 channels (169.425-169.800 MHz) with an alphanumeric display, a clock, two addresses (a personal one and an
"information service" one) and NEC's programming port in the battery compartment.

### Labels
| Label | Format | Meaning |
|---|---|---|
| Red/white sticker | 6 hex digits + `*` | a 22-bit local address in hex |
| Engraved label | `C` + 6 decimal digits + 1 hex digit | the same address: initial address in decimal, then the batch (read from one unit; not NEC's TOKYO HEX, the address × 4, which has 6 hex digits: see [ERMES.md](docs/ERMES.md#writing-an-address-down)) |
| Barcode | 8 digits + 2 characters | probably the serial number |
| Small inner sticker | `68` | matches NEC's default receive-inhibition codes HED/INH (0x68) |

**The label address may not be the programmed one.** On the unit tested, both labels agreed with each other but the
pager answered to a different address, set by the operator. Only reading its memory showed it.

## Kobby / Infomobile
- Infomobile was a Bouygues subsidiary.
  - Technical opening on 29 September 1994, commercial launch in October 1994 (Île-de-France).
  - Then Lille (March 1995) and Lyon (June 1995).
  - About 244 000 subscribers in January 2000.
- The network shrank to Île-de-France and Lyon in 2003 and **shut down on 30 June 2005**. No ERMES network has been on
  air in France since, so the only signal such a pager will hear is your own.
- Network identity, read from a pager: **zone 2, country 08 (France, E.212 MCC 208), operator code 3**. Paging-area
  check off, home channel 8, FSN 8, all subsequences, HNL 0.

## What happened

| Date | Step | Result |
|---|---|---|
| 2026-12-04 | Encoder written from ETS 300 133-4; loopback tests pass | |
| 2026-12-04 | NEC's UCP v6.71 found; its `.ROM` files de-obfuscated | memory map of the PA3E6-1B |
| 2026-12-04 to 06 | Pages to the label address: operator codes 0-7, all 16 channels, then paging areas; hours of sweeps | nothing displayed, but **the pager's clock set itself** from the transmitted time: it hears and decodes the network |
| 2026-12-06 | Programming port: an Arduino Uno as an inverting bridge | after fixing polarity and adding a pull-up, **a full read** |
| 2026-12-06 | Read-out | programmed address ≠ label; operator code 3. Every earlier sweep had paged the wrong address |
| 2026-12-06 | Page to the programmed address, operator 3 | **received**: `01:Bonjour Kobby<` on address 1, `INF:…<` on address 2 |
| 2026-12-06 | UCP's write protocol recovered from the disassembly; own programmer (`kobby_prog.py`) | reading and **writing work**: new power-on message and preformed messages written from the GUI |
| 2026-12-07 | Network controller: continuation, long messages, group calls, roaming, remote programming | loopback-tested |
| 2026-12-07 | Group call to both addresses | received once, filed under address 2 (`INF:`) |
| 2026-12-07 | 1000-character message across three batches | received whole and in order |
| 2026-12-07 | 3300-character message repeated four times | memory overflow: scrambled order, a truncated copy, error messages |
| 2026-12-07 | Pages with the text `--01` … `--10` | the pager shows preformed messages 1-10 |

Details that mattered:
- **Characters are MSB first**, as the spec says. Some decoders bit-reverse them; the pager doesn't.
- **Message numbers:** the pager drops a repeated number, so repeating a page every 12 s is safe for short messages.
  For long messages it is not: the repeats overflow its memory.
- **Preformed messages:** off as delivered. Once turned on, a page whose text is the shift code plus a two-digit
  number calls up a stored text: `--01` … `--10` show preformed messages 1-10. With the "edit by user"
  options, the user can also replace a preformed message or the power-on message with a received message, from the
  pager's own menu.
- **Lead-in:** a pager off-network for years scans before it locks. Sending network-only batches for 24 s before the
  page helps.

## A sister model: NEC PA3E6-1A
Tested on air in November 2026 with another ERMES encoder (osmocom-analog `ermes`), on a single channel. It behaves
like a receiver built to edition 1 (1992) of the air interface:
- **Character set indication (edition 2, 11-bit AIF):** both test pages were dropped and the pager froze until it
  was recovered. Edition 1 has a 5-bit AIF there, with the sets "for future definition".
- **Long-message procedure:** not handled. In the edition 2 form the AIT 000 first part was dropped and the AIT 001
  parts were shown as separate messages; in the edition 1 form (AIT 001 in every part) every part was shown as a
  separate message.
- **Message order in a batch:** it missed its message behind a message to a higher local address and found it
  behind lower ones, so messages are best sent in ascending order of local address.
- **BAI = 1** on a single channel: no lock and no pages, as the standard says home receivers should not lock there.

Whether the -1B does the same is not tested; that is why kobby-ng now runs an edition 1 network by default.

## Open questions
- **Does the Kobby support the long-message procedure** (§10.4, `--long`), and does it alert once or per part? The
  PA3E6-1A does not (above).
- **Its largest single message.** 1000 characters works; 3300 sent once is still to try.
- **Remote programming** (§10.7): does the PA3E6-1B implement it? Its memory has a "REMOTE" area that suggests so.
  Untested, because the programmer can't write that area back if something goes wrong.
- **NEC's receive-inhibition message** (RIH codes SOH/HED/INH/CAN/STX): the format is unknown.
- **Mixed text and preformed messages:** does `Hi --01` show "Hi" plus the stored text? Untested.
- **Factory test mode:** ETS 300 133-5 §4.1 requires one, but the key sequence isn't documented.

## Sources
- ETSI ETS 300 133-1…5 (2nd edition, 1997) and ETR 050. Free from etsi.org; parts 2-4 used here were downloaded to
  `spec/` (not committed).
- NEC Universal Code Programmer v6.71 (`UCPV671.EXE`, `ERM1BV2/V3.ROM`, `NECUCP1.WRI`), in the sister project
  [moto-ng](https://github.com/Emagip/moto-ng/tree/main/nec671).
- https://www.histelfrance.fr/radiomessageriesunilaterales/ (Kobby dates and number blocks)
- https://fr.wikipedia.org/wiki/Infomobile , https://en.wikipedia.org/wiki/ERMES
- https://www.arcep.fr/ (subscriber statistics, 1999-2001)
- https://klaphek.net/nr4/ermes.html (Dutch ERMES overview)
- Decoders: PDW (https://www.discriminator.nl/pdw/), https://github.com/ScottDeLacy/pdw-linux ,
  https://github.com/adswill/OnAir
- http://f4gmu.blogspot.com/2015/12/hackrf-emetteur-pocsag.html (HackRF POCSAG; notes the lack of ERMES encoders)
