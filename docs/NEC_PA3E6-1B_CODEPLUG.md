# NEC PA3E6-1B (Kobby) codeplug map

Source: `ERM1BV3.ROM` from NEC's DOS *Universal Code Programmer* v6.71
(`UCPV671.EXE`, in [moto-ng/nec671](https://github.com/Emagip/moto-ng/tree/main/nec671)). `NECUCP1.WRI` says:

> PA3E6 -1B ERMES (use erm1Bv2.rom for pre June 95, erm1Bv3.rom for post June 95)

The .ROM files are obfuscated text. Decode them with `tools/necrom.py` (method below).
The header names the chip "MK1.5 6250bps", gives the authors (H. Kondo, S. Muramatsu) and dates the
editions 94.12.01 → 95.06.01. The earlier map, `ERM1BV2.ROM`, is headed `;PA3E6-1A/1B`: the -1A and the -1B share
this map, so what is found on one of them applies to the other's codeplug.

## Programming link (from the ROM header and NECUCP1.WRI)
- PC ↔ NEC **EZ2870** interface box: RS-232 at **1200 bit/s, 7 data bits, even parity, 1 stop bit**.
- Interface box ↔ pager: the **programming port in the battery compartment**. With the pager switched off, plug the
  cable in, then switch on. **Three short beeps** mean the pager is in programming mode.
- UCP functions: F1 read, F2 write addresses, F3 write addresses + functions, F4 edit, F8 save/load file,
  F9 NEC defaults.
- The pager side of the link is now documented in [PROGRAMMING_PORT.md](PROGRAMMING_PORT.md).

## Memory map (0x00-0xEF)

| Addr | Contents |
|---|---|
| 0x00 | `MCF1 MCF0` receiving language, `LANG4..0` system language: 00111 ERMES (STD) (default), 00110 English (UK), 00101 Spanish, 00100 German, 00011 French, 00010 Swedish, 00001 Norwegian, 00000 Italian, 01000 / 01001 Optional 1 / 2 (`ERM1BV2.ROM`) |
| 0x01 | normal call alert: speaker / LED / vibrator (N), alert tone form `MFRQ`, frequency `FRQ1..0` |
| 0x02 | low-voltage alert: speaker / LED / vibrator, `LMFRQ`, `LFRQ1..0` |
| 0x03 | volumes and memory-mode alert flags (N = normal, M = memory) |
| 0x04 | urgent speaker / LED / vibrator, `PROUT PRBPS` print-out, `AREA` out-of-area indication |
| 0x05 | `AUTDEL` auto erase, `TMDSP` **clock at standby**, `CTAF` group calls, `LMF` lost-call indication, `ERPF` repeat-call indication |
| 0x06 | `ARTIM` auto reset 8/20 s, `DARTIM` screen reset 20/40 s, `MSGNO1/2` show message number, `TOMOD` tone-only memory |
| 0x07 | `MEMST1..0`, `RCVINH` receiving-inhibition control, `PWRDWR` user-programmable power-on message, `WRDWR WRDENA` preformed messages (called up by a page `--01`…; user-editable: replaced by a received message from the pager's menu) |
| 0x08 | auto reset, memory, alert escalation (`ESCENA ESCSTP`), `ERALT` error indication |
| 0x09 | `CRP(M)`, `LCD(M)` call/message display, `UNUEND` accept "unusual end" |
| 0x0B-0x0F | RIH codes: SOH, HED, INH, CAN, STX (1 byte each) |
| 0x10 | `SYK3..0` synchronisation recovery (1-15, default 5) |
| 0x11 | `LOCK` **home channel lock**, `HOC4..0` **home channel** (0-15, 31 = none; default 8) |
| 0x12 | call mode per address: normal / mail with alert / mail without alert |
| 0x13 | serial in/out polarity, low-voltage-alert polarity |
| 0x14-0x15 | `CHARA` preformed-message shift code |
| **0x16** | `1ZON2..0` zone (1-7, NEC default 2) |
| **0x17** | `1CON6..0` country (0-127, NEC default 1) |
| **0x18** | `1OPE2..0` **operator code** (0-7, NEC default 2) |
| **0x19** | `HOMPA` **check the PA code** (default No), `1PA5..0` paging area (0-63) |
| 0x1A | `1ENL2..0`, `1HNL2..0` cycle battery saving (defaults 2 / 0) |
| 0x1B | `1SM4..0` subsequence mask in the home area (default 31 = all) |
| **0x1C-0x1F** | **ADDRESS1**, 22-bit local address. The UCP shows it as hex 000000-3FFFFF, or ×4 "TOKYO HEX" 000000-FFFFFC. NEC default 318E40 (TOKYO HEX C63900) |
| 0x20-0x25 | the same fields for address 2 |
| 0x26-0x29 | ADDRESS2 |
| 0x2A | `FSN3..0` frequency subset number (default 8) |
| 0x2B | `CKS` checksum of the function area 0x00-0x2B |
| 0x2C-0x36 | REMOTE: parameters for over-the-air (ERMES remote) programming. On the unit read here it held a copy of the second address's network fields and the address itself |
| 0x37 | `RCKS` checksum of the remote area |
| 0x38 | `RIN2..1` |
| 0x3A-0x3D | 4-character PASSWORD (0x20-0x7F; "0000" = none), 0x3E `PASWF` flag |
| 0x3F | MODEL_CODE |
| 0x40-0x4F | PREFORM00 = **power-on message** (16 characters) |
| 0x50-0xEF | PREFORM01..10 = preformed (canned) messages |

What this means for the transmitter:
- The pager compares the network's **zone/country/operator** with bytes 0x16-0x18. It only compares the **PA code** if `HOMPA` is set,
  and on NEC defaults it is not.
- **FSN** (0x2A) only matters if the network sends an FSI other than 30. `kobby_tx.py` sends 30, which every FSN accepts.
- With **`LOCK`**, the pager may only listen on its **home channel** (`HOC`). If channel 1 never works, try others with `--channel`.
  `HOC` 0-15 probably means channels 1-16.
- `AREA` (out-of-area indication) defaults to No. Don't count on an out-of-range icon to show whether the pager has found the network.

Hidden features you could switch on by reprogramming: clock on the standby screen (`TMDSP`), your own power-on message,
preformed replies, print-out of messages over the serial port at 1200/9600 bit/s (`PROUT/PRBPS`), and the alert tones.

## Receiving inhibition (hypothesis)
`RCVINH` "RECEIVING INHIBITION CONTROL" comes with five one-byte "RIH codes":

| Code | NEC default |
|---|---|
| SOH | 0x0D |
| HED | 0x68 |
| INH | 0x68 |
| CAN | 0x51 |
| STX | 0x1B |

This looks like an over-the-air kill switch: a special message (SOH, HED, then INH or CAN) that disables or re-enables the pager.
An operator would use it for unpaid accounts. It is NEC's own feature, not part of the ERMES spec, and the exact message
format is still unknown. On the unit read here `RCVINH` is off, so it doesn't matter for paging it. An inside sticker
reading "68" matches the HED/INH codes.

More from NEC's other maps (UCP v6.71), still unconfirmed on a pager:
- NEC's POCSAG models use the same five codes with different defaults: SOH 0x01, HED 0x68 `h`, INH 0x68 `h`, CAN 0x51
  `Q`, STX 0x02. Their maps add `RINCHA` (the codes sent as control or as printable characters) and `RIN` "RIH Format"
  (Standard / Option). The 21A's change list has "RIH Code (SOH) default 0x0E -> 0x01" (October 1994).
- A guess from the names, not tested: lock = SOH HED INH STX and release = SOH HED CAN STX, as the text of a message to
  the pager's own address. With the ERMES defaults that is `CR h h ESC` and `CR h Q ESC`.
- `RIN2..1` (0x38) would then be the latched inhibit state of addresses 1 and 2.

## The label
On a PA3E6-1A (NEC's default address), the label reads `CODE C63900`: the first address in TOKYO HEX, 0x318E40 × 4.
The -1B read here has a different label ("C" + 6 decimal digits + 1 hex digit, see RESEARCH.md), which can't be TOKYO
HEX (8 characters, not 6). Either way, read the pager before trying to page it (below).

## The clock
ERMES has no "set the clock" message: a pager takes the minute from the cycle number and the hour, date, month and
year from SSI types 0000 and 0001 (see [ERMES.md](ERMES.md)). This map has only `TMDSP` (show the clock on the
standby screen). NEC's later ERMES map for the PA3E6-26B (`ERM26EUR.ROM`, "LAPIS2", 1996) adds `ATADJE` "Auto Time
Adjuster", On by default: the same feature, now switchable.

## The obfuscation
Each byte is substituted through a fixed table. The table is mostly made of groups of four cipher values (`c >> 2`)
that share one XOR key; CR and LF are left alone. A few bytes break the pattern: `0x7B` = `G`, `0x5B` = `'`. It was solved
from known plaintext: hex digits, `bit_rate`, `parity`, `data_bit`, `stop_bit`, `6250bps`, `PA3E6`. A handful of bytes,
probably Shift-JIS punctuation, are still unknown and print as `?`. The table lives in `necpager/cipher.py`.

## Reading and writing a pager

Wiring, the serial protocol (handshake, read and write commands, the XOR 0xAA storage) and the tools are in
[PROGRAMMING_PORT.md](PROGRAMMING_PORT.md). Use `tools/kobby_prog.py` to read, edit and write.

**The address on the label is not necessarily the programmed one.** On the unit tested here, the label and ADDRESS1
differed: the operator had reprogrammed it, with operator code 3. Read the pager before trying to page it.
