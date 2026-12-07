# PA3E6-1B settings

Every setting in NEC's ROM map for the PA3E6-1B (ERM1BV3.ROM), as `tools/kobby_prog.py settings --markdown` prints it. Names are NEC's. "(read-only)" settings live outside the two areas the programmer writes (0x00-0x2A function area, 0x40-0xEF messages): the remote-programming area, the password and the model code are never written. (N) means normal calls, (M) messages, LVA the low-battery alert.

## Addresses

| Setting | Meaning | Values | NEC default |
|---|---|---|---|
| `ADDRESS1` | 1st ADDRESS | 000000-3FFFFF (hex) |  |
| `ADDRESS2` | 2nd ADDRESS | 000000-3FFFFF (hex) |  |

## 1st Address System INFO. Set

| Setting | Meaning | Values | NEC default |
|---|---|---|---|
| `1ZON` | ZONE 1 CODE SET | 1-7 | 2 |
| `1CON` | COUNTRY 1 CODE SET | 0-127 | 1 |
| `1OPE` | OPERATOR 1 CODE SET | 0-7 | 2 |
| `1PA` | PA 1 CODE SET | 0-63 | 0 |
| `1SM` | 1 SM IN HOME AREA | 0-31 | 31 |
| `1HNL` | 1 HNL SET | 0-5 | 0 |
| `1ENL` | 1 ENL SET | 0-5 | 2 |
| `FSN` | FSN SET | 0-15 | 8 |
| `HOC` | HOME CHANNEL SET | 0-15 / None(31) | 8 |

## 2nd Address System INFO. Set

| Setting | Meaning | Values | NEC default |
|---|---|---|---|
| `2ZON` | ZONE 2 CODE SET | 1-7 | 2 |
| `2CON` | COUNTRY 2 CODE SET | 0-127 | 1 |
| `2OPE` | OPERATOR 2 CODE SET | 0-7 | 2 |
| `2PA` | PA 2 CODE SET | 0-63 | 0 |
| `2SM` | 2 SM IN HOME AREA | 0-31 | 31 |
| `2HNL` | 2 HNL SET | 0-5 | 0 |
| `2ENL` | 2 ENL SET | 0-5 | 2 |

## Function Parameters Set

| Setting | Meaning | Values | NEC default |
|---|---|---|---|
| `LANG` | SYSTEM LANGUAGE | ERMES(STD) / Optional 1 / Optional 2 / English(UK) / Spanish / German / French / Swedish / Norwegian / Italian | ERMES(STD) |
| `MESENG` | RECEIVE LANGUAGE | ERMES(STD) / Optional 1 / Optional 2 / Same as System Lang. | Same as System Lang. |
| `ALT1(N)` | ALERT SYSTEM(N) | Normal / Escalation 4sec Step / Escalation 8sec Step | Normal |
| `ALT2(N)` | ALERT FUNCTION(N) | Manual Reset / Auto Reset / w/Recall | Auto Reset |
| `ALT1(M)` | ALERT SYSTEM(M) | Muting / Memory / Flicker / Vibrator / Memory w/Brief / Flicker w/Brief / Vibrator w/Brief | Muting |
| `ALT2(M)` | ALERT FUNCTION(M) | Manual Reset / Auto Reset / w/Recall / w/Prompt(5minute) / w/Prompt(10minutes) / w/Prompt(30minutes) | Auto Reset |
| `ARTIM` | AUTO RESET TIME | 8 Seconds / 20 Seconds | 8 Seconds |
| `LCD(M)` | CALL DISPLAY(M) | CALL Indication / Message Indication | Message Indication |
| `FRQ` | ALERT TONE FREQUENCY | 1.4kHz / 2.1kHz / 2.7kHz / 3.1kHz | 2.7kHz |
| `MFRQ` | ALERT TONE FORM | Single Tone / Dual Tone | Dual Tone |
| `LFRQ` | LOW VOLTAGE ALERT TONE FREQUENCY | 1.4kHz / 2.1kHz / 2.7kHz / 3.1kHz | 1.4kHz |
| `LMFRQ` | LVA TONE FORM | Single Tone / Dual Tone | Single Tone |
| `AREA` | OUT OF AREA INDICATION | No / Yes | No |
| `DARTIM` | SCREEN RESET TIME | 20 Seconds / 40 Seconds | 20 Seconds |
| `ERPF` | ERMES REPEAT CALL INDICATION | No / Yes | Yes |
| `CTAF` | GROUP CALL FUNCTION | No / Yes | Yes |
| `LMF` | LOST CALL INDICATION | No / Yes | Yes |
| `AUTDEL` | AUTO ERASE | No / Yes | No |
| `TOMOD` | TONE ONLY CALL MEMORY | Erase / Memory | Memory |
| `ERALT` | ERROR INDICATION | Yes / No | Yes |
| `PRINT` | PRINT OUT | No / 1200bps / 9600bps | No |
| `CALL1` | CALL MODE(ADDRESS 1) | Normal / Mail w/Alert / Mail w/o Alert | Normal |
| `CALL2` | CALL MODE(ADDRESS 2) | Normal / Mail w/Alert / Mail w/o Alert | Normal |
| `MSGNO1` | MESSAGE NUMBER or INF PREFIX(ADDRESS 1) | Displayed / Not Displayed | Displayed |
| `MSGNO2` | MESSAGE NUMBER or INF PREFIX(ADDRESS 2) | Displayed / Not Displayed | Displayed |
| `HOMPA` | PA CODE USED | No / Yes | No |
| `SYK` | SYNCHRONIZATION RECOVERY | 1-15 | 5 |
| `LOCK` | HOME CHANNEL LOCK | None(STD) / Provided | None(STD) |
| `TMDSP` | CLOCK INDICATION(at Standby Mode) | None(STD) / Provided | None(STD) |
| `UNUEND` | Unusual End | Not Accept / Accept | Accept |
| `SIPOL` | SI Data Porality | 1(-) / 0(+) | 1(-) |
| `SOPOL` | SO Data Porality | 1(-) / 0(+) | 1(-) |
| `LVAPOL` | LVA Porality | 1(+) / 0(-) | 1(+) |
| `NSP(N)` | Normal Call Alert(N) | On / Off | On |
| `NVO(N)` | Normal Call Volume(N) | Max / Min | Max |
| `NLE(N)` | Normal Call LED(N) | On / Off | On |
| `NVI(N)` | Normal Call VIB(N) | On / Off | Off |
| `USP(M)` | Urgent Spk(M) | On / Off | On |
| `UVO(M)` | Urgent Vol(M) | Max / Min | Max |
| `ULE(M)` | Urgent LED(M) | On / Off | On |
| `UVI(M)` | Urgent VIB(M) | On / Off | Off |
| `LSP(M)` | LVA Activation(M) | With Alert / Without Alert | With Alert |
| `LVO(M)` | LVA Vol(M) | Max / Min | Min |
| `LLE(M)` | LVA LED(M) | On / Off | On |
| `LVI(M)` | LVA VIB(M) | On / Off | Off |
| `LSP(N)` | LVA SPK(N) | On / Off | On |
| `LVO(N)` | LVA Vol(N) | Max / Min | Max |
| `LLE(N)` | LVA LED(N) | On / Off | On |
| `LVI(N)` | LVA VIB(N) | On / Off | Off |

## RCV Inhibition Parameters Set

| Setting | Meaning | Values | NEC default |
|---|---|---|---|
| `RCVINH` | RECEIVING INHIBITION CONTROL | No / Yes | No |
| `SOH` | RIH Code SOH | 0x00-0x1F | 0x0D |
| `HED` | RIH Code HED | 0x00-0x7F | 0x68 |
| `INH` | RIH Code INH | 0x00-0x7F | 0x68 |
| `CAN` | RIH Code CAN | 0x00-0x7F | 0x51 |
| `STX` | RIH Code STX | 0x00-0x1F | 0x1B |

## Preformed MSG Parameters Set

| Setting | Meaning | Values | NEC default |
|---|---|---|---|
| `PWRDWR` | POWER ON MESSAGE PROGRAMMING | Fixed / User Programmble | Fixed |
| `WRD` | PREFORMED MESSAGES FUNCTION | No / Fixed ? Programmable / Fixed ? Edit by User | No |
| `CHARA` | PREFORMED MESSAGES SHIFT CODE | text, up to 2 characters | -- |

Confirmed on a PA3E6-1B:
- **Calling up a preformed message:** with `WRD` on, a page whose text is the shift code (`CHARA`) followed by a
  two-digit number shows that preformed message: `--01` … `--10` show `PREFORM01` … `PREFORM10`. Whether it can
  be mixed with ordinary text is untested.
- **"User Programmble" / "Edit by User":** from the pager's menu, the user can replace the power-on message or a
  preformed message with a message the pager has received. "Fixed" means only a programmer can change them.

## Programmable Preform MSG Edit

| Setting | Meaning | Values | NEC default |
|---|---|---|---|
| `PREFORM00` | POWER ON MESSAGE | text, up to 16 characters |  |
| `PREFORM01` | PREFORMED MESSAGE 1 | text, up to 16 characters |  |
| `PREFORM02` | PREFORMED MESSAGE 2 | text, up to 16 characters |  |
| `PREFORM03` | PREFORMED MESSAGE 3 | text, up to 16 characters |  |
| `PREFORM04` | PREFORMED MESSAGE 4 | text, up to 16 characters |  |
| `PREFORM05` | PREFORMED MESSAGE 5 | text, up to 16 characters |  |
| `PREFORM06` | PREFORMED MESSAGE 6 | text, up to 16 characters |  |
| `PREFORM07` | PREFORMED MESSAGE 7 | text, up to 16 characters |  |
| `PREFORM08` | PREFORMED MESSAGE 8 | text, up to 16 characters |  |
| `PREFORM09` | PREFORMED MESSAGE 9 | text, up to 16 characters |  |
| `PREFORM10` | PREFORMED MESSAGE 10 | text, up to 16 characters |  |

## Password Set

| Setting | Meaning | Values | NEC default |
|---|---|---|---|
| `PASSWORD` | PASSWORD (read-only) | text, up to 4 characters |  |
