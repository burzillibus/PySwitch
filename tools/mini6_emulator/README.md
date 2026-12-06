# Mini6 emulator

Runs the **real firmware** from `content/` (config, communication_gx100, inputs_gx100,
display and `lib/pyswitch`) on the desktop with CPython. Only the CircuitPython hardware
layer is replaced:

| Real device | Emulator |
| --- | --- |
| Footswitches (digitalio, GP1/25/24/9/10/11) | commands `1`..`6` (4 = A, 5 = B, 6 = C) |
| 18 NeoPixels | LED colour per switch in the output |
| ST7789 TFT (displayio labels) | list of labels with position, text and colour |
| DIN MIDI UART (busio, GP16/17, ch 1) | byte stream to a **virtual GX-100**, or a real MIDI port |

The virtual GX-100 (`virtual_gx100.py`) listens on channel 1. It handles PC 1–100
(memories U01-1 to U25-4, MAP SELECT = FIX), Control Changes through the current memory's
ASSIGN slots, and Roland RQ1 requests for the current memory and for any address/size inside
the temporary memory (`10 00 00 00` .. `10 00 38 7F`: ASSIGN 1–20, FX Items 1–20). Each memory
has its own byte map of the temporary memory, laid out as in the GX-100 MIDI Implementation
v1.10. It replies with PC/CC echo and DT1 SysEx (with checksum), checks checksums and the
MIDI channel, and sends Active Sensing (`FE`) every 250 ms while powered on.

A received CC is applied through every ASSIGN of the current memory with SW ON and SOURCE =
that CC: if TARGET is 1 (EFFECT ON/OFF) the FX Item `TARGET_FX_ITEM` is switched on for values
>= 64 and off for < 64 (how the Mini6's 127/0 drive a TOGGLE ASSIGN); other targets are only
logged. The CC is echoed when CC echo is on. `gx fx N` toggles FX Item N on the panel and
transmits the CCs whose ASSIGN targets its ON/OFF.

### Default patches

| Memory | ASSIGNs (slot: SOURCE -> TARGET) | FX Items on | Stomp LEDs after sync (2 / 3 / B / C) |
| --- | --- | --- | --- |
| PC 1, U01-1 | 1: CC64 -> FX3 ON/OFF, 2: CC65 -> FX5 ON/OFF, 3: CC66 -> FX7 ON/OFF; CC67 none | 3, 7 | RED / OFF / BLUE / OFF |
| PC 2, U01-2 | 1: CC65 -> FX6 with **SW OFF**, 5: CC67 -> FX4, 9: CC64 -> FX1, 12: CC66 -> FX2 (all ON/OFF); CC65 effectively none | 2, 4 | OFF / OFF / BLUE / ORANGE |
| PC 3, U01-3 | 1: CC64 -> FX1 **target 2** (a parameter, not ON/OFF), 2: CC65 -> FX2, 3: CC66 -> FX3, 4: CC67 -> FX4 (ON/OFF) | 1, 2, 4 | OFF / GREEN / OFF / ORANGE |
| PC n >= 4 (memory m = n - 1) | slot i+1: CC(64+i) -> FX ((3m + i) mod 20) + 1 ON/OFF, i = 0..3 | those with (m + i) mod 3 != 0 | from the formula, e.g. PC 10: OFF / GREEN / BLUE / OFF |

All ASSIGNs use MODE TOGGLE. Edits (`gx assign`, `gx fx`, CCs) are kept per memory for the
whole run (the real unit drops unsaved edits when the memory changes).

## Usage

```bash
# interactive (type commands, 'help' lists them)
python3 tools/mini6_emulator/emulator.py

# scripted trace
python3 tools/mini6_emulator/emulator.py --script "1; 6; 6; 4"
python3 tools/mini6_emulator/emulator.py --script-file tools/mini6_emulator/scenarios/smoke.txt

# machine-readable final state (for QA assertions)
python3 tools/mini6_emulator/emulator.py --json --script "1; 5"

# GX-100 MIDI TX settings off
python3 tools/mini6_emulator/emulator.py --no-pc-echo --no-cc-echo --script "2; 1; 6"

# Mini6 first: GX-100 off at start, switched on later
python3 tools/mini6_emulator/emulator.py --gx-off --script-file tools/mini6_emulator/scenarios/startup_mini6_first.txt

# slower GX-100 replies (ms) and every Active Sensing byte in the log
python3 tools/mini6_emulator/emulator.py --gx-latency 30 --show-as --script "gx pc 5; wait 1"

# drive the real GX-100 through its USB-MIDI port (pip install mido python-rtmidi)
python3 tools/mini6_emulator/emulator.py --midi-port "GX-100"
```

Commands: `1..6`, `hold N SEC`, `down N`, `up N`, `gx pc N`, `gx fx N`, `gx state`,
`wait SEC`, `show`, `log`, `quit`, and:

| Command | Effect |
| --- | --- |
| `gx assign SLOT CC FXITEM [TARGET]` | Current memory: ASSIGN SLOT (1–20) = SW ON, SOURCE CC, TARGET_FX_ITEM FXITEM, TARGET (default 1 = EFFECT ON/OFF), MODE TOGGLE. `FXITEM` 0 disables the slot. Not transmitted. |
| `gx off` | GX-100 powered off: no replies, no Active Sensing, incoming MIDI ignored. |
| `gx on` | GX-100 powered on: Active Sensing resumes, memory kept, no PC sent. |
| `gx burst N N ...` | Panel selects several memories back to back (no pause in between). |
| `gx latency MS` | Delay before GX-100 messages reach the Mini6 (default 0). |

Flags: `--gx-memory N`, `--no-pc-echo`, `--no-cc-echo`, `--gx-off` (start powered off),
`--gx-latency MS`, `--show-as` (log every Active Sensing byte; by default they are hidden and
only counted), `--json`, `--quiet`, `--midi-port NAME`, `--no-color`.

The `--json` state has `gx100.cc`: for CC 64–67 the FX Item their ASSIGN switches (or null) and
whether it is on, plus `fx_on` (all FX Items on), `powered` and `active_sensing_sent`.

## Scenarios

`scenarios/*.txt` (expected results in the comments):

| File | Flags | Checks |
| --- | --- | --- |
| `smoke.txt` | – / `--no-pc-echo --no-cc-echo` | STOMP toggles, NAVI, panel change |
| `idle_no_polling.txt` | – | no RQ1 while idle (startup sync during boot only) |
| `navi_limits.txt` | – / `--gx-memory 100` / `--no-pc-echo` | NAVI limits |
| `navi_panel_follow.txt` | – | NAVI follows panel PCs |
| `rapid_presses.txt` | – | rapid taps in STOMP and NAVI |
| `stomp_sync.txt` | – / `--no-cc-echo` / `--no-pc-echo` | stomp LEDs follow panel PCs |
| `stomp_sync_navi.txt` | `--no-pc-echo` | stomp LEDs follow NAVI PCs |
| `startup_gx_first.txt` | – / `--gx-memory 2` | startup sync, GX-100 already on |
| `startup_mini6_first.txt` | `--gx-off` | RQ1 every ~3 s, sync as soon as Active Sensing starts |
| `gx_power_cycle.txt` | – | no RQ1 while off, resync after Active Sensing resumes |
| `assign_per_patch.txt` | – | different CC -> FX Item per patch, SW OFF slot, `gx assign` |
| `unassigned_cc_off.txt` | – | CC without ON/OFF ASSIGN (or on a parameter) shown OFF |
| `rapid_patch_changes.txt` | – / `--no-pc-echo` | superseded syncs with 30 ms latency, `gx burst` |

## Limits

The emulator does not measure RAM on the RP2040, real display rendering (fonts, wallpaper),
or real DIN timing (use `gx latency` to slow the replies down). It uses the pure-Python
`adafruit_midi` from `web/htdocs/python`, not the `.mpy` build on the device. The virtual
GX-100 never puts Active Sensing inside a SysEx message; the MIDI standard allows a real unit
to do so, and `adafruit_midi` would then drop that DT1 (the Mini6 resends it after 500 ms). Check those on the device after `./copy_to_midicaptain.sh`.
