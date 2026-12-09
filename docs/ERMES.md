# ERMES, explained

ERMES (*European Radio MEssage System*) is the pan-European paging standard of the 1990s, ETSI **ETS 300 133**. It was
designed to replace national systems (POCSAG, Eurosignal) with one network that a pager could roam across. It ran
in France (Kobby/Infomobile, Tam-Tam), Italy, Germany, Spain and elsewhere until the early 2000s.

This guide covers the air interface, with what this project learned by making a real pager respond. Section numbers
(§) refer to **ETS 300 133-4** (November 1997, air interface version 02.01) unless another part is named.

| Part | Contents |
|---|---|
| ETS 300 133-1 | general description |
| ETS 300 133-2 | service aspects: message types and lengths, character sets (annex B), priorities |
| ETS 300 133-3 | network aspects: the network controller and its interfaces |
| **ETS 300 133-4** | **air interface: everything on this page** |
| ETS 300 133-5 | receiver conformance |

All parts are free from etsi.org (`https://www.etsi.org/deliver/etsi_i_ets/300100_300199/3001330N/`).

### Two editions
ETS 300 133-4 has two editions: **edition 1** (July 1992) and **edition 2** (November 1997, air interface version
02.01). Pagers built before 1997 follow edition 1, and they may not understand what edition 2 added. kobby-ng runs an
**edition 1 network by default**. `--network-version 2.1` makes it an edition 2 network, which allows the options
marked **(ed.2)**:

| Edition 2 only | Edition 1 instead |
|---|---|
| SSI type 0010, the network's version, sent in the 13-type SSI cycle (`--ssi spec`, §5.3.2.1) | types 0000 and 0001 only (`--ssi time`, the default) |
| long message: first part AIT 000 (110 with a character set), the others 001 (101) (Table 10) | AIT 001 in every part, with the same AIF (ed.1 §6.5.1.2.1) |
| character set indication: 11-bit AIF with UMI, alert, set and category (Fig.13), with defined sets such as Cyrillic 00101 (ETS 300 133-2 table B.13) | a 5-bit AIF, with the sets "for future definition" (ed.1 §6.5.1.2.3); not sent here |
| message number 0 on an individual call, "when the message numbering is deactivated" (Table 8) | 0 only for group calls (ed.1 §6.5.1) |

A NEC PA3E6-1A (the -1B's sister model) dropped pages with the 11-bit character set AIF and froze until recovered. It
does not handle the long-message procedure: in the edition 2 form it dropped the AIT 000 first part and showed the
others as separate messages, and in the edition 1 form it showed every part as a separate message (see
[RESEARCH.md](../RESEARCH.md)).

---

## 1. The radio layer

### Channels
Sixteen 25 kHz channels: **fn = 169.400 MHz + n × 25 kHz**, n = 1…16 (169.425 to 169.800 MHz) (§8.2). A network can use
one channel or several; pagers scan.

### Modulation
**4-PAM/FM**, i.e. four-level FSK, at **3125 symbols/s = 6250 bit/s** (§8.3). Each symbol carries two bits,
MSB pair first, Gray-coded:

| Bits | Frequency |
|---|---|
| `10` | carrier + 4687.5 Hz |
| `11` | carrier + 1562.5 Hz |
| `01` | carrier − 1562.5 Hz |
| `00` | carrier − 4687.5 Hz |

The phase is continuous. A premodulation low-pass shapes the pulses; the spec gives an amplitude and group-delay mask
drawn around a 3.9 kHz (−3 dB) filter. `ermes/modem.py` uses a Gaussian filter with the same 3 dB point, which fits the
mask.

The levels are only 3125 Hz apart, so frequency error matters. A transmitter a few kHz off (an uncorrected HackRF
crystal at 169 MHz can be 2-3 kHz off) moves every symbol toward its neighbour. `--ppm` corrects it.

---

## 2. Time: everything is locked to UTC

```
sequence     60 min   = 60 cycles          (the cycle number is the minute of the hour)
cycle         1 min   = 5 subsequences     (SSN 0..4, starting on each UTC minute)
subsequence  12 s     = 16 batches A..P    = 2500 codewords = 75 000 bits
batch                 = 154 codewords      (A..O; 0.7392 s)
                        190 codewords      (the 16th slot; 0.912 s)
codeword     30 bits  = 4.8 ms
```

ERMES is **synchronous**. A pager knows the time and wakes only for its own batch, in the subsequences and cycles it
is set to watch. That is how it saves battery. It is also why the pager's clock syncs to the network, and why a
transmitter has to follow the UTC grid (§4.1, §12).

### Batches and channel shifting
Every receiver belongs to one of 16 **batches** (A-P), given by the last 4 bits of its address. On channel 1, slot n
carries batch n. Each other channel is shifted by one batch (Figure 3, channel order 1, 3, 5, … 15, 16, 14, … 2), so a
receiver can step through the channels and meet its batch on each in turn without missing a message.

Example: a batch G receiver (G = 6) on channel 1 must be addressed in slot 6, which starts
6 × 154 × 30 / 6250 = **4.4352 s** after the start of each subsequence.

---

## 3. Inside a batch

```
| PR | SYN | SI | SI | SSI | I x IA | J x APT | K codeblocks of 9 codewords (interleaved) |
 sync part  system info     address partition   message partition
```

| Part | Size | Coding | Contents |
|---|---|---|---|
| Preamble (PR) | 30 bits | raw | `00 10 00 10 …`: bit synchronisation |
| Sync word (SYN) | 30 bits | raw | `10 00 10 10 00 10 00 00 10 10 00 00 10 10 10` |
| System information | 2 codewords | BCH | network identity and time (section 4) |
| Supplementary SI | 1 codeword | BCH | rotating extra information (section 4) |
| Initial addresses | I codewords | BCH | who is called in this batch, highest first |
| APT | J codewords | raw | `10 01 00 11 10 00 01 10 00 10 00 11 10 01 00`: end of the address partition |
| Message partition | K × 9 codewords | BCH + interleaving | messages separated by delimiters |

`J = 9 − ((4 + I) mod 9)`: just enough terminators that the message partition starts on a codeblock boundary, with at
least one (five when I = 0). The message partition fills the rest of the batch: `K = (length − 5 − I − J) / 9`, at most
16 codeblocks (20 in the long slot). Unused message codewords are filled with **message delimiters**
(`11 01 01 01 11 10 01 11 11 10 11 10 11 10 11`).

### Error correction (§6)
Everything except the preamble, sync word, APT and delimiter is a **BCH(30,18)** codeword: 18 information bits, then
12 check bits.

- Generator: g(x) = x¹² + x¹¹ + x⁹ + x⁷ + x⁶ + x³ + x² + 1 (0x1ACD).
- Minimum distance 6: it corrects two bit errors and detects three.
- The raw words (APT, delimiter) are at least 6 bits from every codeword, so a receiver can tell them apart even with
  errors.

### Interleaving (§7)
Only the message partition is interleaved, in blocks of 9 codewords. A block is written as 9 rows of 30 bits and sent
**column by column**: bit 29 of codewords 1…9, then bit 28 of codewords 1…9, and so on. A burst of up to 18 bit errors
then lands as at most two errors in each codeword, which BCH can correct.

---

## 4. System information: what the network says about itself

### SI: two codewords in every batch (§5.3.1)
```
word 1: country (7) | operator (3) | paging area (6) | ETI (1) | BAI (1)
word 2: FSI (5)     | cycle (6)    | SSN (3)         | batch (4)
```

| Field | Meaning |
|---|---|
| **Country, operator** (with the zone, below) | the network's **operator identity**, OPID = zone (3) + country (7) + operator (3) bits. France is E.212 MCC 208: zone 2, country 08. **A pager only accepts its home OPID** (or one it has been told to roam to). |
| **Paging area** (PA, 0-63) | which part of the network this transmitter covers. Pagers can be told to check it. |
| ETI | external traffic indicator: this batch addresses roaming (external) receivers. |
| BAI | border area indicator: near another network; home pagers should not lock here. |
| **FSI** (frequency subset indicator) | which pagers may receive on this channel. Each pager stores an FSN (0-15). **FSI 30 means everyone**, which is what single-channel networks send (§9.2). |
| Cycle, SSN, batch | where this batch is in time. A pager uses it to find its place in the UTC grid. |

### SSI: one codeword in every batch (§5.3.2)
4-bit type (SSIT) + 14-bit field. **Only three types are defined**:

| SSIT | Field |
|---|---|
| 0000 | zone (3) \| local hour (5) \| day of month (5) \| reserved |
| 0001 | day of week (3, Monday = 1) \| month (4) \| year since 1990 (7) |
| 0010 | (edition 2) network's air-interface version: main (7) . sub (7), e.g. 02.01 |

The standard sets no schedule for edition 1. Real networks sent 0000 and 0001 by turns, which is `--ssi time` (the
default here: one type per subsequence). An edition 2 network steps through 13 type values, one per batch
(§5.3.2.1): `--ssi spec`, which needs `--network-version`.

The pager takes its **date and time** from these fields, and the **zone** half of the OPID from SSIT 0000.
(The minutes and seconds come from the cycle number and the batch timing.) This is why a Kobby's clock sets itself
correctly as soon as it hears this transmitter, even if no message ever reaches it.

---

## 5. Addressing: how a pager knows it's being called

A receiver's identity, its **RIC** (radio identity code), is the OPID plus a **22-bit local address**. The local address
splits into:

```
local address (22 bits) = initial address (18 bits) | batch (4 bits)
```

The whole RIC is 35 bits (§3.1, Figure 1):

| | Zone | Country | Operator | Initial address | Batch |
|---|---|---|---|---|---|
| Bits | 3 | 7 | 3 | 18 | 4 |
| 2-1-2, local address 0x318E40 | `010` | `0000001` | `010` | `110001100011100100` | `0000` |

`kobby_tx.py info` prints it for any address and network.

### Writing an address down
One local address, several spellings:

| Form | 0x318E40 (NEC's default address) | Where it is used |
|---|---|---|
| hex | `0x318E40` | the standard's bit fields; the -1B's red sticker (6 hex digits and `*`) |
| decimal | `3247680` | |
| NEC "TOKYO HEX": the local address × 4, 6 hex digits | `C63900` | NEC's programming software can show ADDRESS1 this way ([codeplug](NEC_PA3E6-1B_CODEPLUG.md)); the label of a PA3E6-1A reads `CODE C63900` |
| initial address + batch | 202980 (0x318E4), batch A | what goes on air: the IA codeword in batch A's address partition |

`kobby_tx.py` takes the first three (`--address 0x318E40`, `3247680` or `nec-C63900`), and so do `serve`, the JSON
API and the web console. The leading `C` of `C63900` is only the first hex digit: every address from 0x300000 up
starts with C to F in TOKYO HEX.

The engraved label of the -1B tested here reads `C` + 6 decimal digits + 1 hex digit, read in RESEARCH.md as the initial
address in decimal and the batch (0x318E40 would read `C2029800`). That is 8 characters, so it can't be TOKYO HEX
(6). One more label next to its programmed or sticker address would confirm the reading.

**Not a receiver's:** an initial address of eighteen ones, local addresses 0x3FFFF0-0x3FFFFF. It is the group initial
address: with a 4-bit CTAP pointer it makes the common temporary address of a group call (§10.3), and the PAD in an
empty address partition uses it. `kobby_tx.py` refuses it as `--address`.

Calling a receiver takes two steps (§10.2):

1. **Initial address (IA).** In the address partition of *its own batch*, the network sends the 18-bit initial address
   as a BCH codeword. Pagers in that batch compare it with their own and, on a match, stay awake. Within one network
   the IA and the batch already identify one local address, but a roaming receiver from another network may have the
   same one; the header settles it.
2. **Message header.** In the message partition of that batch or a later one, the message itself starts with a
   36-bit header that holds the full 22-bit local address. The receiver keeps listening until it finds its address or
   times out: 12 s after the batch with its IA, or if the paging area changes (§10.8).

Initial addresses in a batch are sorted highest first (§5.4). A receiver can stop listening once it has seen an
address below its own (§11.1).

### Battery saving: which subsequences and cycles a pager watches (§11)
- **Subsequence mask (SM)**, 5 bits: which of the 5 subsequences of each minute it wakes in. Default 11111 (all).
- **HNL / ENL** (0-5): how many low bits of the **cycle number** must match the low bits of its initial address. Only
  those minutes are watched. HNL applies in the home network, ENL elsewhere. 0 means every minute; 5 means 2 minutes
  out of 60.

A transmitter that wants to be sure to reach an unknown pager must send in a minute that every setting accepts. The
cycle whose number equals the initial address modulo 32 is watched whatever HNL/ENL is (`kobby_tx.py info` lists
them). `sweep --hnl-safe` holds each attempt through one of those minutes.

---

## 6. Messages

### The header (§5.5.1, 36 bits = 2 codewords)
```
local address (22) | message number (5) | external bit (1) | AII (1) | VIF (7)
```

- **Message number** 1-31, counting per receiver. The pager uses it to spot missed messages (the "lost call"
  indication) and to drop repeats: the same number sent twice is one message. 0 is reserved for group calls and for
  networks that don't number messages.
- **External bit:** the receiver is roaming. The header is then followed by its home OPID (13 bits).
- **AII:** additional information follows (section 7). Without it, the VIF is:

```
VIF (AII = 0):  reserved (1) | category (2) | urgent (1) | alert type (3)
category:       00 tone only   01 numeric   10 alphanumeric   11 transparent data
```

The first 18 bits of the header are the initial address, so the first header codeword is identical to the
initial-address codeword.

### Message data (§5.5.4)
After the header (and OPID/additional information, padded with zeros to a whole codeword), the characters are packed
continuously into the 18-bit information fields, **MSB first**:

| Category | Bits per character | End of message | Filler up to the codeword boundary |
|---|---|---|---|
| Numeric | 4 (`0-9 / space U - . %`, table B.1) | none | spaces |
| Alphanumeric | 7 (table B.3) | EOM `0010001` (DC1) | more EOM |
| Transparent data | 1 | a single 1 bit | zeros |

The alphanumeric table (ETS 300 133-2 annex B.3) is the same as the later **GSM 03.38** default alphabet: `@`=0,
`£`=1, `$`=2, … `A`=0x41, with accented letters such as é è à ç ä ö ñ ü. It has no ê, ô or €: `ermes/charset.py`
replaces those with plain letters.

(Edition 2) With `--charset 5` an alphanumeric message is sent in the optional Cyrillic set (ETS 300 133-2 table
B.13, character set indicator 00101, with the Ukrainian letters Є І Ї Ґ), and the indicator goes in the AIF of AIT 100
AIN 0010. Annex B defines other optional sets; only those with a table in `ermes/charset.py` are accepted, and for
alphanumeric messages only.

The bit order puzzled some decoders. The spec says MSB first, and a real Kobby shows text correctly that way
(`--lsb-chars` exists only to test the alternative).

### Delimiters (§5.5.5)
Every message is preceded and followed by a **message delimiter**, and a single delimiter separates two messages.
Leftover codewords at the end of the message partition are more delimiters.

### Worked example
Page `0x123456` with the text `Hi`, message number 1:

| Step | Value |
|---|---|
| Initial address, batch | `0x12345` = 74565, batch 6 = **G** |
| IA codeword (sent in batch G's address partition) | `010010001101000101` + check `011111110110` = `0x123457F6` |
| Header | `0100100011010001010110` `00001` `0` `0` `0100000` (alphanumeric, not urgent, alert 0) |
| Data | `H`=`1001000`, `i`=`1101001`, EOM `0010001`, then EOM filler: 36 bits = 2 codewords |
| Message partition | delimiter, `0x123457F6`, `0x1822005C`, `0x24692C6B`, `0x09122F5D`, delimiter, delimiters to the end; interleaved by 9 |

---

## 7. Additional information: everything beyond a plain page

With **AII = 1** the 7-bit VIF changes meaning: 3 bits of **additional information type (AIT)** and 4 bits of
**number (AIN)** (§5.5.1.2). An **additional information field (AIF)** of variable length follows the header (after
the home OPID, for a roaming receiver), padded to a whole codeword.

| AIT | Purpose | AIN | AIF |
|---|---|---|---|
| 000 / 001 | long message, first / next part (edition 1: 001 in every part) | urgent (1) + alert type (3) | category (2) + link counter (16) |
| 110 / 101 | (edition 2) the same, with an additional character set | same | category (2) + link counter (16) + set (5) + reserved (2) |
| 010 | **remote programming** of the receiver | what to change | function (2) + data |
| 100 | miscellaneous | 0001: latest message number; 0010: character set | none; or (edition 2) urgent (1), alert (3), set (5), category (2) |
| 111 | group call pointer | pointer 0-15 | none |

### 7.1 Messages longer than a batch: continuation (§10.5, §10.6)
A message does not have to fit in one batch. When the message partition is full, the message simply carries on
**right after the address partition of the next batch**, with no delimiter, and can continue into the next
subsequence. One batch holds about 360 alphanumeric characters; the system maximum is **9000 alphanumeric characters,
16 000 digits or 65 535 data bits** (ETS 300 133-2 §4.2). The receiver has to stay awake for the whole message.

*Tested on a Kobby:* a 1000-character message spanning three batches arrived whole and in order. Repeating a
3300-character message four times in a row overflowed its memory, and the copies came out scrambled and cut short.

### 7.2 The long-message procedure (§10.4)
For messages sent in pieces, with gaps in between: each **part** is a complete, separately addressed message (its own
initial address, its own header, the same message number). In edition 2 the first part has AIT 000 and the others
001; edition 1 has only 001, in every part, so a receiver tells the first part by having nothing open. Every part's
AIF carries a **link counter**, the number of message bits still to be sent including this part, so the receiver
knows when it is complete and whether a part is missing. Parts that are not last carry no filler; numeric and data
parts must therefore end on a codeword boundary.

The spec's example: an urgent alphanumeric message (alert 4) of 10 000 bits in three parts has link counters 10 000,
8000 and 3000. Parts must follow each other within the receiver's active-cycle interval plus one minute.

### 7.3 Group calls: common temporary addresses (§10.3)
One text to many receivers, sent once:
1. Each member gets its initial address in its own batch, as usual, and "start[s] searching for its local address in
   subsequent batches".
2. Each member then gets a two-codeword message to its own local address with AIT = 111 and a **pointer** (AIN, 0-15),
   in a later batch (Fig.21 shows them in later batches; the receiver test figure of ETS 300 133-5, Fig.16, has the
   pointer in the same batch: `--group-same-batch`). The member builds the **common temporary address (CTA)** =
   eighteen 1 bits + the 4-bit pointer.
3. The text is sent once, addressed to the CTA, with message number 0. Each member files it under the number it got in
   step 2.

A member searches for 12 s from the start of the batch with its initial address (§10.8.2): a message for it, its
pointer and the text, must begin in one of the 15 batches after that batch. A pointer is free for another group from
the 16th batch after its previous group's last initial address. kobby-ng starts a call only when the text can begin by
then, and drops one whose members' batches are spread too far apart (send it as two calls).

The text to the CTA has the highest address there is, so it is the last message of its batch.

*Tested on a Kobby:* a group call to both of its addresses arrived once, filed under the second address (with the
pointers in the batch of the initial addresses, before the change to later batches).

### Messages in a batch: the order
The standard sets no order for the messages of a batch (§5.5), but a receiver looking for its message stops when it
meets a message to a higher local address than its own: a NEC PA3E6-1A missed its message behind a higher one and
found it behind lower ones. kobby-ng sends them in ascending order of local address, so a message that runs on into the
next batches (§10.5) has to be the highest of its batch. One that would run on behind a higher one waits for its
receiver's next batch, and the others go first. A batch that carries message words but no initial address (the rest of
a long message, a group text) gets a PAD, an initial address of eighteen ones, as in the receiver tests (ETS 300 133-5
§7.1.2, Fig.4): some receivers and decoders skip the message partition of a batch with no initial address.

### 7.4 Roaming (external) receivers (§5.5.2, §9.4)
A receiver outside its home network is addressed with the external bit set, and the header is followed by its
**home OPID** (13 bits), because local addresses are only unique within one network. Batches that carry roaming
receivers' initial addresses set **ETI** in their SI.

### 7.5 Remote programming (§10.7, Tables 12-14)
Receivers that support it accept changes to their stored parameters by radio. The basic RIC can never be erased.

| AIN | Changes | AIF after the function bits |
|---|---|---|
| 0001 | extra initial addresses (more RICs) | zone, country, operator (ignored) + initial address (18) |
| 0010 | accepted paging areas | zone, country, operator (ignored) + PA (6) |
| 0100 | associated operator identities (networks treated as home) | zone (3) + country (7) + operator (3) |
| 1000 | subsequence mask and HNL in the home network | SM (5) + HNL (3) |
| 0111 | the same outside the home network | SM (5) + ENL (3) |

Function bits: `00` add (replace for 1000/0111), `01` remove, `10` restore defaults (all PAs, default SM/HNL/ENL, no
extra addresses). A guide with a test procedure: [REMOTE_PROGRAMMING.md](REMOTE_PROGRAMMING.md). This is a standard feature,
separate from manufacturer-specific remote controls such as NEC's
"receive inhibition" codes (see the [codeplug doc](NEC_PA3E6-1B_CODEPLUG.md)).

### 7.6 Miscellaneous
- **Latest message number** (AIT 100, AIN 0001, no AIF and no text): tells a receiver which message number was sent
  last, so it can report a gap.
- **Character set** (AIT 100, AIN 0010): the AIF selects one of 32 additional character sets for this message and
  carries the urgent flag, alert type and category that the VIF would have held. Set 0 is the basic table; the
  others were never defined.

---

## 8. What a pager needs before it shows anything

From experience with a Kobby (NEC PA3E6-1B), in the order things go wrong:

1. **The right frequency and clean modulation:** channel, ppm, deviation. The pager's clock setting itself from the
   SSI is a good sign that it hears and decodes batches.
2. **The right network identity:** zone, country and operator must match its programmed home OPID. Kobby used
   **zone 2, country 08, operator 3**. If the pager is set to check the paging area, that must match too.
3. **The right address:** the address on the label may not be the one programmed. On the Kobby tested here, the label
   and the programmed address differed. Reading the memory through the programming port is the only sure way to know.
4. **The right batch, at the right time:** the initial address must be in the receiver's batch slot of the correct
   channel, in a subsequence and minute it watches.
5. **A sensible message number:** the same number again is a repeat and is ignored.

A pager that has been off-network for years scans channels before it locks on, so send network-only batches for a
while (here: 24 s) before the page.

---

## 9. Glossary

| Term | Meaning |
|---|---|
| AII / AIT / AIN / AIF | additional information indicator / type / number / field |
| APT | address partition terminator |
| BAI | border area indicator |
| Batch | 1/16 of a subsequence; also the group (A-P) a receiver belongs to |
| CTA / CTAP | common temporary address / its pointer, for group calls |
| ENL / HNL | cycle-level battery saving outside / inside the home network |
| EOM | end-of-message character (DC1, `0010001`) |
| ETI | external traffic indicator |
| FSI / FSN | frequency subset indicator (sent) / number (stored in the pager) |
| IA | initial address: the 18 high bits of the local address |
| IVR1 | air-interface version (02.01 for the 1997 edition) |
| OPID | operator identity: zone + country + operator |
| PA | paging area |
| PNC | paging network controller |
| RIC | radio identity code: OPID + local address |
| SI / SSI / SSIT | system information / supplementary SI / its type |
| SM | subsequence mask |
| SSN | subsequence number (0-4) |
| UMI | urgent message indicator |
| VIF | variable information field (last 7 header bits) |
