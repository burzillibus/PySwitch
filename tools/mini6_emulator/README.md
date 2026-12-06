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
(memories U01-1 to U25-4, MAP SELECT = FIX), CC 64–67 (FX Items 1–4), and Roland RQ1
requests for the current memory and FX Item state. It replies with PC/CC echo and DT1 SysEx,
and checks checksums and the MIDI channel.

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

# drive the real GX-100 through its USB-MIDI port (pip install mido python-rtmidi)
python3 tools/mini6_emulator/emulator.py --midi-port "GX-100"
```

Commands: `1..6`, `hold N SEC`, `down N`, `up N`, `gx pc N`, `gx fx N`, `gx state`,
`wait SEC`, `show`, `log`, `quit`.

## Limits

The emulator does not measure RAM on the RP2040, real display rendering (fonts, wallpaper),
or real DIN timing. Check those on the device after `./copy_to_midicaptain.sh`.
