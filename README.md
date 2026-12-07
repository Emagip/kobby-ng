# kobby-ng

An **ERMES** paging transmitter for HackRF / PortaPack, written to bring a 1990s French **Kobby** pager
(NEC PA3E6-1B / EM9000, Infomobile/Bouygues, network shut down 30 June 2005) back to life.

As far as I can tell this is the first open-source ERMES *encoder*. Public tools only decode ERMES.
Everything is built from the ETSI standard ETS 300 133 (free from etsi.org).

## Status (v0.5.0)

| | |
|---|---|
| BCH(30,18), framing, interleaving, SI/SSI, 4-FSK modulator | ✅ matches spec test vectors; loopback-tested with noise |
| Live TX via `hackrf_transfer`, IQ files (cs8 / PortaPack .C16 / cf32) | ✅ generates about 14× faster than real time at 2 Msps |
| Reference receiver / capture decoder (`ermes_rx.py`) | ✅ for checking real transmissions with an RTL-SDR |
| NEC UCP .ROM decoder (`necrom.py`) | ✅ PA3E6-1B codeplug map recovered ([docs](docs/NEC_PA3E6-1B_CODEPLUG.md)) |
| **Received by the real pager** | ✅ 2026-12-06: alphanumeric pages on both of a Kobby's addresses (personal and `INF:` information service) |
| Reading the pager's settings (Arduino bridge + NEC UCP in DOSBox-X) | ✅ [how](docs/NEC_PA3E6-1B_CODEPLUG.md#reading-a-pager-confirmed-2026-12-06) |
| Pager programmer (`kobby_prog.py`: read, edit, write, GUI) | reading ✅; writing tested on a simulated pager only, not yet on the real one |
| Network controller: messages across batches (up to 9000 characters), long-message procedure, group calls, roaming receivers, character sets, over-the-air programming, live `serve` mode | ✅ loopback-tested against the reference receiver; not yet tried on the pager |
| PortaPack Mayhem app | not yet ([issue #3147](https://github.com/portapack-mayhem/mayhem-firmware/issues/3147)) |

## Quick start

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # or use system numpy
python3 -m unittest discover -s tests

# 1. find the real address and operator code: read the pager (see docs/NEC_PA3E6-1B_CODEPLUG.md).
#    The label sticker is the factory address; Kobby programmed its own (operator code 3).
tools/kobby_tx.py info --address 0x357F44 --operator 3

# 2. send a page
tools/kobby_tx.py page --address 0x357F44 --operator 3 --text "Salut depuis 2026" --hackrf

# more: long text continues across batches on its own; other call types
tools/kobby_tx.py page --address 0x357F44 --operator 3 --group 0x30D404 --text "to both" --hackrf   # group call
tools/kobby_tx.py page --address 0x357F44 --operator 3 --long --text "..." --hackrf                # long-message procedure
tools/kobby_tx.py serve --operator 3 --listen 2147 --hackrf     # keep transmitting; type 'ADDRESS text' lines

# can't read the pager? sweep instead; each step pages "OPx PAy" so the screen says which code worked
tools/kobby_tx.py sweep --address 0x357F44 --operators 0-7 --channel all --hnl-safe --hackrf
```

### Read and change the pager's settings

Needs the Uno bridge (`tools/arduino/kobby_bridge`, wiring in
[the codeplug doc](docs/NEC_PA3E6-1B_CODEPLUG.md#reading-a-pager-confirmed-2026-12-06)) and NEC's map
`ERM1BV3.ROM` from UCP v6.71 (not included; give it once with `--rom`).
The settings are listed in [docs/PA3E6-1B_SETTINGS.md](docs/PA3E6-1B_SETTINGS.md).

```sh
tools/kobby_prog.py --rom ~/nec671/ERM1BV3.ROM gui        # or, without a window:
tools/kobby_prog.py read -o pager.bin                     # open the port, THEN switch the pager on
tools/kobby_prog.py set pager.bin TMDSP=Provided "PREFORM00=  BONJOUR" -o new.bin
tools/kobby_prog.py write new.bin                         # reads, backs up, lists changes, asks, writes, verifies
```

Every read and every pre-write state is saved to `~/.local/share/kobby-ng/backups/`. Only the function area
(0x00-0x2B, checksum recomputed) and the messages (0x40-0xEF) are ever written, as NEC's programmer does.

Power on the pager while the transmitter is running. A pager that has been off-network for a long time scans before it
locks, which is why `page` sends `--lead` seconds (default 24) of network-only signal before the message.

### PortaPack

```sh
tools/kobby_tx.py page --address 0x00275D --operator 3 --text "Hi" --out KOBBY.C16 --sample-rate 500e3 --duration 60
```
Copy `KOBBY.C16` and `KOBBY.TXT` to the SD card and play them with Mayhem's **Replay** app.
The `.TXT` holds the centre frequency, which includes the IF offset.

### Check what goes on air

```sh
rtl_sdr -f 169425000 -s 1000000 -n 30000000 cap.cu8   # RTL-SDR next to the HackRF
tools/ermes_rx.py cap.cu8 --sample-rate 1e6
```
To cross-check with a decoder that is independent of this code, feed PDW (Windows/Wine) the FM-discriminator audio.

## Things to try when the pager stays silent
0. **Read the pager first.** The sticker in the battery compartment may not be the programmed address: on the unit
   this was tested with, the sticker said `00275D` and the pager answered to a different address. Sweeps can't find that.
1. `sweep --operators 0-7 --channel all --hnl-safe --ssi time`: the operator code is the main unknown. The country (08)
   and zone (2) are France's E.212 code. This sends all 16 channels at once and holds each code through a minute the pager
   must be awake in whatever its battery-saving setting (`info` lists them; :21 and :53 for address 0x00275D). That makes
   it about 4 h for 8 codes. The fixed antenna icon and the clock sync do not depend on the operator code, so don't treat
   them as proof.
2. If it beeps but shows rubbish, add `--lsb-chars` (the bit order of characters is the one detail the spec leaves ambiguous).
3. The pager may be locked to a home channel (codeplug `LOCK`/`HOC`). `--channel all` covers that; the 16 channels
   share the power, which costs 12 dB per channel.
4. `--pas 0-63` in `sweep`, in case the pager checks the paging area (`HOMPA`; off by default).
5. `--ppm`: HackRF clock error. The 4-FSK levels are only 3.1 kHz apart, so check the offset with `ermes_rx.py`.
6. The pager may have been inhibited over the air by Kobby (see the codeplug doc).

## Safety and legality
169.4–169.8125 MHz is no longer a paging band; it is short-range-device spectrum (metering, social alarms, hearing aids).
The defaults are the HackRF's minimum: `--tx-gain 0`, amp off, and the signal is placed 250 kHz above the tuned centre so
LO leakage stays off-channel. Keep the antenna off or use an attenuator, with the pager next to the HackRF.

## Layout

| Path | |
|---|---|
| `ermes/bch.py` | BCH(30,18) encoder and 2-error corrector |
| `ermes/protocol.py` | batches, subsequences, SI/SSI, message encoding, channel timing |
| `ermes/charset.py` | ERMES alphanumeric (≈ GSM 03.38) and numeric sets |
| `ermes/modem.py` | 4-FSK modulator / discriminator, IQ formats |
| `ermes/pnc.py` | network controller: schedules calls across batches (long, group, remote programming…) |
| `ermes/rx.py` | reference receiver (follows messages across batches, assembles long messages and group calls) |
| `tools/kobby_tx.py` | transmitter CLI |
| `tools/ermes_rx.py` | capture decoder |
| `necpager/` | pager programmer: ROM-map parser (`rommap`), serial protocol (`link`), GUI, simulated pager |
| `tools/kobby_prog.py` | pager programmer CLI and GUI launcher |
| `tools/necrom.py` | NEC UCP .ROM decoder |
| `tools/pager_serial.py` | programming-port listener (read-only by default) |
| `tools/arduino/kobby_bridge/` | Arduino sketch: USB to inverted-TTL serial bridge for the programming port |
| [RESEARCH.md](RESEARCH.md) | the pager, the protocol, history, hacks, sources |
| [docs/NEC_PA3E6-1B_CODEPLUG.md](docs/NEC_PA3E6-1B_CODEPLUG.md) | pager memory map from NEC's programmer |
| [docs/PA3E6-1B_SETTINGS.md](docs/PA3E6-1B_SETTINGS.md) | every pager setting and its values |

Sister project: [moto-ng](https://github.com/Emagip/moto-ng) (Motorola Memo Express / France Télécom Tatoo, POCSAG).
