# kobby-ng

**An ERMES paging transmitter for the HackRF, and the tools to bring a 1990s pager back to life.**

ERMES was Europe's paging standard (ETSI ETS 300 133). Its networks went dark in the early 2000s; the French Kobby
network (Infomobile) closed on 30 June 2005. Decoders for ERMES exist, but as far as I know this is the first
open-source **encoder**. It is written from the ETSI specification and tested on a real NEC PA3E6-1B "Kobby" pager.

```
$ tools/kobby_tx.py page --address 0x123456 --text "Bonjour Kobby" --hackrf
```
```
 ┌───────────────────┐
 │ 01:Bonjour Kobby< │      what a Kobby showed, 21 years after its network shut down
 └───────────────────┘
```

## What's in it

- **The transmitter.** Builds the whole air interface:
  - BCH(30,18), interleaving, system information, the date and time;
  - 4-FSK at 6250 bit/s on one or all 16 channels, locked to UTC like a real network.
  - It streams to `hackrf_transfer` or writes IQ files (HackRF, PortaPack `.C16`).
- **Every message type in the spec:**
  - tone, numeric, alphanumeric and transparent data;
  - messages of any length up to the system's 9000 characters;
  - the long-message procedure, group calls, roaming receivers, extra character sets;
  - over-the-air programming;
  - a `serve` mode that keeps a network on air and takes pages from a terminal or a TCP port, optionally with
    background traffic and random pages to your pager.
- **A web console** (`kobby_web.py`). It runs a live network with background traffic, from a browser or a JSON API:
  - messages, and random pages to your own pager at a rate you choose, with editable message templates;
  - over-the-air programming;
  - system information and SSI changed while on air, including the date and hour pagers are given.
- **A reference receiver** that decodes IQ captures, for checking what goes on air with an RTL-SDR.
- **A pager programmer** for NEC ERMES pagers. It talks to the programming port through an Arduino and reads, edits
  and writes every setting, from the command line or a GUI. It works from NEC's own model definition files.

## Status

| | |
|---|---|
| Pages received by a real pager | ✅ alphanumeric, on both of its addresses |
| Group call | ✅ received |
| Message spanning several batches (1000 characters) | ✅ received whole |
| Long-message procedure, roaming, character sets, remote programming | loopback-tested only |
| Reading the pager's memory | ✅ |
| Writing the pager's memory | ✅ power-on message, preformed messages and settings, from the GUI |
| PortaPack Mayhem app | not yet: IQ files play with the Replay app ([Mayhem issue #3147](https://github.com/portapack-mayhem/mayhem-firmware/issues/3147)) |

## Getting started

You need Python 3 with numpy, and a HackRF with `hackrf_transfer` (`apt install hackrf`), or a PortaPack.

```sh
git clone https://github.com/Emagip/kobby-ng && cd kobby-ng
python3 -m pip install -r requirements.txt
python3 -m unittest discover -s tests
```

**1. Find the pager's address.** Don't trust the sticker. On the pager tested here, the programmed address was
different. Read it through the programming port ([how](docs/PROGRAMMING_PORT.md)):
```sh
tools/kobby_prog.py --rom /path/to/ERM1BV3.ROM read -o pager.bin   # open the port first, then switch the pager on
tools/kobby_prog.py show pager.bin                                  # ADDRESS1, ADDRESS2, operator code…
```

**2. Check how it will be paged** (no radio):
```sh
tools/kobby_tx.py info --address 0x123456
```

**3. Send a page.** Keep the pager next to the HackRF, at minimum power (see [Safety](#safety-and-the-law)):
```sh
tools/kobby_tx.py page --address 0x123456 --text "Bonjour" --hackrf
```
The defaults are Kobby's network: zone 2, country 08, operator 3, channel 1. A page starts with 24 s of network-only
signal (the pager scans and sets its clock), then repeats the message every 12 s for a minute. A repeat has the same
message number, so the pager shows it only once.

**More:**
```sh
tools/kobby_tx.py page --address 0x123456 --group 0x0ABCD6 --text "to both" --hackrf     # group call
tools/kobby_tx.py page --address 0x123456 --text "$(cat long.txt)" --hackrf              # up to 9000 characters
tools/kobby_tx.py page --address 0x123456 --long --text "$(cat long.txt)" --hackrf       # in parts, one every 12 s
tools/kobby_tx.py page --address 0x123456 --numeric --text "0612345678" --urgent --hackrf
tools/kobby_tx.py serve --listen 2147 --hackrf          # a live network: type "0x123456 hello", or use nc
tools/kobby_tx.py serve --traffic 6 --random 0x123456:10 --hackrf   # with background traffic, and random pages to you
tools/kobby_web.py --mine 0x123456 --hackrf             # the same with background traffic, in a browser: http://127.0.0.1:8073/
tools/kobby_tx.py page --address 0x123456 --text hi --out KOBBY.C16 --sample-rate 500e3  # for PortaPack Replay
tools/kobby_prog.py gui                                 # edit the pager's settings
```

**If nothing arrives:** check the address and operator code first (read the pager). Then check the frequency error:
transmit to a file, or capture with an RTL-SDR, and look at the offset `tools/ermes_rx.py` reports. Correct it with
`--ppm`. If you can't read the pager, `sweep` tries operator codes and paging areas one by one.

## Documentation

| | |
|---|---|
| [docs/ERMES.md](docs/ERMES.md) | **the ERMES protocol explained**: radio, timing, batches, addressing, messages, every procedure, with a worked example |
| [docs/TOOLS.md](docs/TOOLS.md) | every command and option |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | how the code works and how to extend it |
| [docs/REMOTE_PROGRAMMING.md](docs/REMOTE_PROGRAMMING.md) | over-the-air programming: what each item does, how to test it |
| [docs/PROGRAMMING_PORT.md](docs/PROGRAMMING_PORT.md) | NEC programming port: wiring an Arduino, the serial protocol |
| [docs/NEC_PA3E6-1B_CODEPLUG.md](docs/NEC_PA3E6-1B_CODEPLUG.md) | the pager's memory map |
| [docs/PA3E6-1B_SETTINGS.md](docs/PA3E6-1B_SETTINGS.md) | all 88 pager settings and their values |
| [RESEARCH.md](RESEARCH.md) | the pager, the network's history, what was tried and found, open questions |
| [CHANGELOG.md](CHANGELOG.md) | versions |

## Layout

```
ermes/       the ERMES library: bch, charset, protocol, pnc (network controller), modem, rx
necpager/    NEC pager programmer: cipher, rommap, link, app, gui, fakepager
tools/       kobby_tx.py, ermes_rx.py, kobby_prog.py, necrom.py, diagnostics, Arduino sketches
tests/       python3 -m unittest discover -s tests
docs/        documentation
```

## Safety and the law

169.4-169.8125 MHz is no longer a paging band. In Europe it is now used by short-range devices, including **social
alarms and hearing aids**. Transmit only what a pager on your desk needs:

- The defaults are the HackRF's minimum: `--tx-gain 0`, amplifier off.
- The signal sits 250 kHz away from the tuned centre, so the HackRF's LO leakage stays off the channels.
- Use no antenna (or a dummy load or attenuator) with the pager right next to the HackRF.

You are responsible for complying with your local regulations.

## Thanks and related work

- ETSI, for publishing ETS 300 133 for free.
- NEC's Universal Code Programmer v6.71, which documented the pager's memory map without meaning to.
- [PDW](https://www.discriminator.nl/pdw/) and other decoders, which kept ERMES knowledge alive.
- Sister project: [moto-ng](https://github.com/Emagip/moto-ng) (Motorola / France Télécom Tatoo, POCSAG).

MIT licence.
