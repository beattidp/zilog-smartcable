# Zilog USB Smart Cable (`04e3:0001`) Protocol Specification

- **Version:** 0.1 (eZ80 ZDI verified; Z8 Encore! OCD slated for future expansion)
- **Date:** 2026-12-02
- **Sources:**
  - Linux `usbmon` captures of ZDS II communicating with an eZ80L92 target (`00_vm_attach_idle.pcap` through `04_zds_disconnect.pcap`).
  - Zilog *eZ80L92 MCU Product Specification* (`PS0130`, Tables 90–98, Zilog Debug Interface).

---

## 1. USB Transport Layer

- **Device:** `04e3:0001` (`ZiLOG, Inc.`, `USB Smart Cable`, `bcdDevice 1.80`, USB 2.0 High-Speed)
- **Control Endpoint (`EP 0`):** Standard USB enumeration only (`GET_DESCRIPTOR`, `SET_CONFIGURATION(1)`). **No proprietary vendor control requests or host firmware uploads are used.**
- **Interface 0:** Vendor-Specific (`Class 0xFF`, `SubClass 0x01`, `Protocol 0x01`)
- **Bulk Endpoints:**
  - `EP 0x02 OUT` (Host → Cable, 512 B max packet)
  - `EP 0x81 IN` (Cable → Host, 512 B max packet)

### Packet Framing

Every message on both `EP 0x02 OUT` and `EP 0x81 IN` uses a **3-byte little-endian length prefix** (24-bit total packet length including the 3-byte header):

```text
Offset  Size  Description
------  ----  -----------------------------------------------------------
0       2     uint16_le total packet length (including this 3-byte header)
2       1     0x00 (high byte of uint24_le length, or flags = 0)
3       N-3   Payload
```

- **Host → Cable (`EP 0x02 OUT`):** NUL-terminated (`0x00`) ASCII command script (may embed inline binary literals).
- **Cable → Host (`EP 0x81 IN`):** ASCII uppercase hexadecimal string with **inline run-length encoding (RLE)** (not NUL-terminated):
  - First **6 ASCII hex characters** = 3-byte status code (`"000000"` = success).
  - Remaining bytes = hex-encoded contents of the script output buffer `[]` (when flushed by `$`), where repeated bytes are compressed inline:
    - **Literal byte:** 2 ASCII hex characters (`0–9`, `A–F`).
    - **Short RLE (`0x01`–`0x0F`):** Single binary byte `N` (`1..15`) followed by 2 ASCII hex characters representing the byte repeated `N` times (e.g. `\x0f55` = 15× `0x55`).
    - **Extended RLE (`0x81`, `0x82`, ...):** Control byte `0x80 | K` followed by a `K`-byte **big-endian** unsigned repeat count `N`, followed by 2 ASCII hex characters (e.g. `\x81\x40C9` = 64× `0xC9`; `\x82\x01\x2cAA` = 300× `0xAA`).

---

## 2. Smart Cable Embedded Script Language

The USB Smart Cable runs an embedded expression/script interpreter. **All numeric literals are hexadecimal** (e.g., `10` = `0x10`, `A` = `0x0A`, `86` = `0x86`, `12D` = `0x12D`).

| Token | Meaning | Observed Example |
| :--- | :--- | :--- |
| `Rxx` | Read or write register `0xXX` (`R00–R30` target ZDI; `RE0–RFF` cable internal). | `R16=07`, `V00=R03`, `[]=R10` |
| `Vxx` | Smart Cable VM scratchpad variable (`V00`–`V07` observed). | `V04=80`, `V01=V01-3` |
| `.` | Reset/clear the output buffer `[]` (length = 0). | `.[]=R00[]=R01[]=R02$` |
| `[]` | Append a byte to the output buffer. | `[]=R10` |
| `[i]` | Index byte `i` of the output buffer. | `[2]=R12`, `[V01++]` |
| `[start:len]` | Block transfer of `len` (hex) bytes starting at `start`. | `.[0:86]=R20`, `REA=[0:4]` |
| `.[]="HEX..."` | Load hex-encoded bytes into `[]`. | `.[]="00000064"REA=[0:4]` |
| `.[]=<len>:<raw>` | Load `<len>` (hex) raw binary bytes into `[]`. | `.[]=4:\x82\x02\x81\x84` |
| `@` | Current length of the output buffer `[]`. | `{@:R24=[V01++]...}` |
| `$` | Flush/transmit `[]` back to host on `EP 0x81 IN`. | `.[]=R03$` |
| `#` | Query cable capabilities/identification into `[]`. | `.#$` → `0102FF20002000` |
| `_<ms>` | Delay/sleep (hex milliseconds). | `_100` |
| `{count:body}` | Loop up to `count` (hex) times (empty count = infinite until break). | `{A:_100V00=R03\(V00!=FF)}` |
| `\(cond)` / `\1` | Conditional or unconditional loop break. | `\(V00!=FF)`, `\1` |
| `cond?a:b` | C-style ternary expression. | `(R03&10)?08:09` |
| `& \| << >> - ++ == != !` | Bitwise, arithmetic, and logical operators. | `R10\|(R11<<8)\|(R12<<10)` |

---

## 3. Smart Cable Internal Registers (`RE0–RFF`)

| Reg | Direction | Observed Values & Function |
| :--- | :--- | :--- |
| `REA` | W (4 B) | Cable timing/clock parameter; initialized with `"00000064"`. |
| `REC` | R (1 B) | Cable/interface status; returned `0x20` when connected to eZ80. |
| `RED` | W (1 B) | Target protocol mode select (`0x01` = eZ80 2-wire ZDI). |
| `REE`, `REF` | R (1 B ea) | Cable firmware revision bytes; `.[]=REF[]=REE$` returned `01 80` (`v1.80`). |
| `RF0` | W (1 B) | Cable/target control state (`0x00` init/disconnect; `0x28`, `0x39` active). |
| `RF2–RF5`, `RFC–RFD` | W (1 B) | ZDI interface configuration (`RF2=03 RF3=40 RF4=03 RF5=80 RFC=03 RFD=20`). |
| `RFA` | W (1 B) | Target debug/step strobe (`0x00` idle; toggled `0x01`/`0x00` around single-step). |
| `RFB` | W (1 B) | ZDI clock divider (`RFB=1` at 50 MHz, `RFB=8` at 5 MHz, `RFB=11` alt-freq, verified from ZDS II Mini-eNet captures). |

---

## 4. eZ80L92 ZDI Register Map (`R00–R30`, PS0130 Tables 90–98)

| ZDI Addr | Write-Only Register | Read-Only Register | Notes |
| :---: | :--- | :--- | :--- |
| `0x00`–`0x02` | `ZDI_ADDR0_L/H/U` | `ZDI_ID_L`, `ZDI_ID_H`, `ZDI_ID_REV` | eZ80L92 ID = `06 00 <rev>` (observed `06 00 AA`) |
| `0x03` | — | `ZDI_STAT` | Bit 7 `ZDI_ACTIVE`, Bit 5 `HALT_SLP`, Bit 4 `ADL`, Bit 3 `MADL`, Bit 2 `IEF1` |
| `0x04`–`0x0E` | `ZDI_ADDR1..3_L/H/U` | — | Hardware breakpoint address match registers |
| `0x10` | `ZDI_BRK_CTL` | `ZDI_RD_L` | Write: Bit 7 `BRK_NEXT`, Bit 0 `SINGLE_STEP` (`0x81`). Read: Data Low |
| `0x11` | `ZDI_MASTER_CTL` | `ZDI_RD_H` | Write: Bit 7 `ZDI_RESET` (`0x80`). Read: Data High |
| `0x12` | — | `ZDI_RD_U` | Read: Data Upper (`[23:16]` or `MBASE`) |
| `0x13`–`0x15` | `ZDI_WR_DATA_L/H/U` | — | 24-bit write data staging for `ZDI_RW_CTL` |
| `0x16` | `ZDI_RW_CTL` | — | `00/80` `{MBASE,F,A}`, `01/81` `BC`, `02/82` `DE`, `03/83` `HL`, `04/84` `IX`, `05/85` `IY`, `06/86` `SP`, `07/87` `PC`, `08` Set ADL, `09` Reset ADL, `0A` `EXX`, `0B` `EX AF,AF'` |
| `0x17` | `ZDI_BUS_CTL` | `ZDI_BUS_STAT` | External `BUSREQ`/`BUSACK` control during ZDI debug |
| `0x20` | — | `ZDI_RD_MEM` | Read byte at PC and auto-increment PC |
| `0x21`–`0x25` | `ZDI_IS4`..`ZDI_IS0` | — | Instruction Store (writing `ZDI_IS0=0x25` executes the stuffed opcode) |
| `0x30` | `ZDI_WR_MEM` | — | Write byte at PC and auto-increment PC |

---

## 5. Verified eZ80 ZDI Sequences

| Operation | Verified Smart Cable Script | Observed Response |
| :--- | :--- | :--- |
| **Cable Query** | `.#$` | `000000` + `0102FF20002000` (`[0:3]` flags, `[3:5]` big-endian TX buffer `0x2000`=8192 B, `[5:7]` big-endian RX buffer `0x2000`=8192 B) |
| **Firmware Rev** | `.[]=REF[]=REE$` | `000000` + `0180` |
| **Connect & Halt** | `RED=01RFB=1RFA=00RF0=0RF2=03RF3=40RF4=03RF5=80RFC=03RFD=20R11=80V00=0{A:_100V00=R03\(V00!=FF)}V04=80R10=V04V00=R03V01=!(V00>>7).[]=(V00!=FF)?((V00&20)?2:V01):3$` | `000000` + `00` (halted) |
| **Read ZDI ID** | `.[]=R00[]=R01[]=R02$` | `000000` + `0600AA` |
| **Read ZDI_STAT** | `.[]=R03$` | `000000` + `90` |
| **Read 24-bit PC** | `V00=(R03&10)?08:09R16=08R16=07.[]=R10[]=R11[]=R12{:\(V00==08)R16=00[2]=R12\1}R16=V00$` | `000000` + `<PC_L><PC_H><PC_U>` |
| **Single-Step** | `R10=81RFA=01R10=V04RFA=0` (+ Read PC) | `000000` + stepped PC |
| **Block Read Memory** | Save PC/ADL → set PC to `(addr - 1) & 0xFFFFFF` → `.[0:<len+1>]=R20` → restore PC/ADL → `$` (discard dummy byte 0) | `000000` + `<dummy><hex bytes>` |
| **Block Write Memory** | Save PC/ADL → set PC to `addr` → `.[]=<len>:<raw>R30=[0:<len>]` → restore PC/ADL | `000000` (verified byte-exact on eZ80L92 SRAM) |
| **Read I/O Port** | Save PC/AF/ADL → `.R23=<port>R24=38R25=EDR16=00[]=R10` → restore PC/AF/ADL → `$` | `000000` + `<byte>` |
| **Write I/O Port** | Save PC/AF/ADL → `R24=<val>R25=3ER23=<port>R24=39R25=ED` → restore PC/AF/ADL | `000000` |
| **Go (Resume)** | `V04=V04&7FR10=V04` | `000000` |
| **Disconnect** | `V04=V04&87R10=V04`, then `RF0=0` | `000000`, `000000` |
