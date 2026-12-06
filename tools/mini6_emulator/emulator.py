#!/usr/bin/env python3
"""Mini6 emulator: runs the real firmware from content/ on the desktop.

The firmware's own config.py, communication_gx100.py, inputs_gx100.py and
display.py are loaded unchanged; only the CircuitPython hardware layer is
replaced (see shims.py). By default the DIN MIDI port is wired to a virtual
GX-100 (see virtual_gx100.py).

Usage:
  python3 tools/mini6_emulator/emulator.py                 # interactive
  python3 tools/mini6_emulator/emulator.py --script "1; 6; 6; 4"
  python3 tools/mini6_emulator/emulator.py --script-file steps.txt --json
  python3 tools/mini6_emulator/emulator.py --midi-port "GX-100"   # real unit via USB-MIDI (needs mido + python-rtmidi)

Commands (interactive or in a script, separated by ';' or new lines):
  1..6            tap footswitch (4 = A, 5 = B, 6 = C)
  hold N SEC      hold footswitch N for SEC seconds
  down N / up N   press / release footswitch N
  gx pc N         GX-100 front panel selects memory PC N (1..100) and transmits it
  gx fx N         GX-100 front panel toggles FX Item N (transmits CCs ASSIGNed to its ON/OFF)
  gx assign SLOT CC FXITEM [TARGET]
                  current memory: ASSIGN SLOT (1..20) = SOURCE CC, TARGET_FX_ITEM FXITEM,
                  TARGET (default 1 = EFFECT ON/OFF), MODE TOGGLE. FXITEM 0 disables the slot
  gx burst N N .. GX-100 front panel selects several memories back to back (no pause)
  gx latency MS   GX-100 reply/transmit latency in milliseconds (default 0)
  gx off          GX-100 powered off: no replies, no Active Sensing
  gx on           GX-100 powered on: Active Sensing resumes, memory kept, no PC sent
  gx state        print GX-100 state
  wait SEC        let the firmware run for SEC seconds
  show            print display, LEDs and recent MIDI
  log             print full MIDI log
  quit
"""

import argparse
import json
import os
import select
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import shims
from virtual_gx100 import VirtualGX100

# Footswitch number -> GPIO (see pyswitch/hardware/devices/pa_midicaptain_mini_6.py)
SWITCH_GPIO = {1: 1, 2: 25, 3: 24, 4: 9, 5: 10, 6: 11}
SWITCH_LABEL = {1: "1", 2: "2", 3: "3", 4: "A", 5: "B", 6: "C"}


class Emulator:
    def __init__(self, args):
        self.bus = shims.HardwareBus()
        self.midi_log = []
        self.color = sys.stdout.isatty() and not args.no_color
        self.json_mode = args.json
        shims.install(self.bus)

        if args.midi_port:
            self.gx = None
            self.bus.peer = _MidoPeer(args.midi_port, self._log)
        else:
            self.gx = VirtualGX100(
                memory = args.gx_memory - 1,
                pc_echo = not args.no_pc_echo,
                cc_echo = not args.no_cc_echo,
                log = self._log,
                powered = not args.gx_off,
                show_as = args.show_as,
                latency = args.gx_latency / 1000.0,
            )
            self.bus.peer = self.gx

        self._boot()

    # ------------------------------------------------------------------ boot
    def _boot(self):
        # Mirrors content/code.py (normal operation branch).
        from pyswitch.misc import get_option
        from config import Config
        from pyswitch.controller.controller import Controller
        from pyswitch.controller.midi import MidiController
        from pyswitch.ui.UiController import UiController

        gx100 = get_option(Config, "deviceProfile", "kemper") == "gx100"
        if gx100:
            from communication_gx100 import Communication
            from inputs_gx100 import Inputs
        else:
            from communication import Communication
            from inputs import Inputs
        from display import Splashes

        self.inputs = Inputs
        self.colors = _color_table()
        self.controller = Controller(
            led_driver = shims.FakeLedDriver(self.bus),
            protocol = get_option(Communication, "protocol", None),
            midi = MidiController(routings = Communication["midi"]["routings"]),
            config = Config,
            inputs = Inputs,
            ui = UiController(
                display_driver = shims.FakeDisplayDriver(self.bus),
                font_loader = shims.FakeFontLoader(),
                splash_callback = Splashes,
            ),
        )
        self.controller.init()
        self.run_for(0.5)

    # ------------------------------------------------------------------ running
    def tick(self):
        if not self.controller.tick():
            raise SystemExit("Controller stopped")

    def run_for(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.tick()
            time.sleep(0.001)

    def press(self, n):
        self.bus.pressed.add(SWITCH_GPIO[n])

    def release(self, n):
        self.bus.pressed.discard(SWITCH_GPIO[n])

    def tap(self, n, hold = 0.08):
        self.press(n)
        self.run_for(hold)
        self.release(n)
        self.run_for(0.3)

    def _log(self, direction, text):
        self.midi_log.append((round(time.monotonic(), 3), direction, text))

    # ------------------------------------------------------------------ commands
    def execute(self, line):
        parts = line.strip().lower().split()
        if not parts:
            return True
        cmd = parts[0]
        try:
            if cmd.isdigit() and int(cmd) in SWITCH_GPIO:
                self.tap(int(cmd))
            elif cmd == "hold":
                self.press(int(parts[1])); self.run_for(float(parts[2])); self.release(int(parts[1])); self.run_for(0.3)
            elif cmd == "down":
                self.press(int(parts[1])); self.run_for(0.1)
            elif cmd == "up":
                self.release(int(parts[1])); self.run_for(0.3)
            elif cmd == "wait":
                self.run_for(float(parts[1]))
            elif cmd == "gx":
                self._gx_command(parts[1:])
            elif cmd == "show":
                pass
            elif cmd == "log":
                for entry in self.midi_log:
                    print("  %9.3f  %s  %s" % entry)
                return True
            elif cmd in ("quit", "exit", "q"):
                return False
            else:
                print("Unknown command: " + line.strip())
                return True
        except (IndexError, ValueError, KeyError):
            print("Bad arguments: " + line.strip())
            return True
        return True

    def _gx_command(self, parts):
        if not self.gx:
            print("gx commands need the virtual GX-100 (not available with --midi-port)")
            return
        if parts[0] == "pc":
            self.gx.select_memory(int(parts[1]) - 1)
            self.run_for(0.3)
        elif parts[0] == "fx":
            self.gx.toggle_fx(int(parts[1]))
            self.run_for(0.3)
        elif parts[0] == "assign":
            slot, cc, item = int(parts[1]), int(parts[2]), int(parts[3])
            target = int(parts[4]) if len(parts) > 4 else 1
            if not 1 <= slot <= 20 or not 0 <= item <= 20:
                raise ValueError()
            self.gx.set_assign(slot, cc, item, target)
            self._log("GX", "ASSIGN %d = CC %d -> FX %d target %d (memory PC %d, not transmitted)"
                      % (slot, cc, item, target, self.gx.memory + 1))
        elif parts[0] == "burst":
            for pc in parts[1:]:
                self.gx.select_memory(int(pc) - 1)
            self.run_for(0.3)
        elif parts[0] == "latency":
            self.gx.latency = float(parts[1]) / 1000.0
        elif parts[0] == "off":
            self.gx.power_off()
            self.run_for(0.3)
        elif parts[0] == "on":
            self.gx.power_on()
            self.run_for(0.3)
        elif parts[0] == "state":
            # stderr in --json mode keeps stdout parseable
            print("GX-100: " + self.gx.state_text(), file = sys.stderr if self.json_mode else sys.stdout)
        else:
            raise ValueError()

    # ------------------------------------------------------------------ state
    def state(self):
        labels = []
        _collect_labels(self.bus.root_group, 0, 0, labels)
        leds = {}
        for index, inp in enumerate(self.inputs):
            assignment = inp["assignment"]
            n = [k for k, v in SWITCH_GPIO.items() if v == assignment["model"].port][0]
            rgb = tuple(self.bus.pixels[assignment["pixels"][0]])
            leds[SWITCH_LABEL[n]] = {"rgb": list(rgb), "color": self._name(rgb)}
        return {
            "display": [
                {"x": x, "y": y, "text": text, "color": self._name(color)}
                for (y, x, text, color) in sorted(labels) if text
            ],
            "leds": leds,
            "gx100": None if not self.gx else {
                "powered": self.gx.powered,
                "memory_pc": self.gx.memory + 1,
                "fx_on": [i for i in range(1, 21) if self.gx.fx_on(i)],
                # CC -> FX Item it switches ON/OFF (None = no ASSIGN) and its state
                "cc": {
                    str(cc): {"fx": self.gx.cc_item(cc),
                              "on": bool(self.gx.cc_item(cc) and self.gx.fx_on(self.gx.cc_item(cc)))}
                    for cc in (64, 65, 66, 67)
                },
                "active_sensing_sent": self.gx.active_sensing_sent,
            },
            "midi": [{"t": t, "dir": d, "msg": m} for (t, d, m) in self.midi_log],
        }

    def render(self, midi_since = 0):
        s = self.state()
        out = ["┌─ Mini6 display " + "─" * 30]
        for item in s["display"]:
            out.append("│ y=%3d x=%3d  %-22s %s" % (item["y"], item["x"], item["text"].replace("\n", " / "), item["color"]))
        out.append("├─ LEDs " + "─" * 39)
        rows = [("1", "2", "3"), ("A", "B", "C")]
        for row in rows:
            cells = []
            for key in row:
                led = s["leds"].get(key)
                cells.append("%s %s %-7s" % (key, self._swatch(led["rgb"]) if led else " ", led["color"] if led else "?"))
            out.append("│ " + "   ".join(cells))
        if self.gx:
            out.append("├─ GX-100: " + self.gx.state_text())
            if not self.gx.show_as:
                out.append("│  (Active Sensing FE every 250 ms while on: %d sent, hidden; --show-as to log)" % self.gx.active_sensing_sent)
        new = self.midi_log[midi_since:]
        if new:
            out.append("├─ MIDI " + "─" * 39)
            # Collapse repeated request/reply pairs (e.g. periodic polling).
            lines = []
            for t, d, m in new:
                lines.append("%s  %s" % (d, m))
            collapsed = []
            i = 0
            while i < len(lines):
                for width in (2, 1):
                    block = lines[i:i + width]
                    count = 1
                    while lines[i + count * width:i + (count + 1) * width] == block and len(block) == width:
                        count += 1
                    if count > 1:
                        break
                for j, line in enumerate(block):
                    collapsed.append(line + ("   ×%d" % count if count > 1 and j == len(block) - 1 else ""))
                i += width * count
            for line in collapsed[-14:]:
                out.append("│ " + line)
        out.append("└" + "─" * 46)
        print("\n".join(out))

    def _name(self, rgb):
        if rgb is None:
            return "-"
        rgb = tuple(rgb)
        if max(rgb) == 0:
            return "OFF"
        best, best_score = "?", -1
        for name, ref in self.colors.items():
            score = _cosine(rgb, ref)
            if score > best_score:
                best, best_score = name, score
        return best

    def _swatch(self, rgb):
        if not self.color:
            return "■" if max(rgb) else "□"
        if max(rgb) == 0:
            return "\033[90m○\033[0m"
        scale = 255 / max(rgb)
        r, g, b = (int(c * scale) for c in rgb)
        return "\033[38;2;%d;%d;%dm●\033[0m" % (r, g, b)


def _collect_labels(group, ox, oy, out):
    if group is None:
        return
    gx, gy = ox + getattr(group, "x", 0), oy + getattr(group, "y", 0)
    for item in group:
        if isinstance(item, list):
            _collect_labels(item, gx, gy, out)
        elif hasattr(item, "text") and hasattr(item, "anchored_position"):
            x, y = item.anchored_position
            out.append((int(gy + y), int(gx + x), item.text or "", item.color))


def _color_table():
    from pyswitch.colors import Colors
    return {k: v for k, v in vars(Colors).items() if k.isupper() and isinstance(v, tuple) and max(v) > 0}


def _cosine(a, b):
    num = sum(x * y for x, y in zip(a, b))
    den = (sum(x * x for x in a) ** 0.5) * (sum(y * y for y in b) ** 0.5)
    return num / den if den else 0


class _MidoPeer:
    """Bridges the emulated DIN port to a real MIDI port (e.g. GX-100 USB-MIDI)."""

    def __init__(self, name, log):
        try:
            import mido
        except ImportError:
            raise SystemExit("--midi-port needs: pip install mido python-rtmidi")
        self._mido = mido
        match = lambda names: next((n for n in names if name.lower() in n.lower()), None)
        in_name, out_name = match(mido.get_input_names()), match(mido.get_output_names())
        if not in_name or not out_name:
            raise SystemExit("MIDI port '%s' not found. Inputs: %s Outputs: %s"
                             % (name, mido.get_input_names(), mido.get_output_names()))
        self._in, self._out = mido.open_input(in_name), mido.open_output(out_name)
        self._buf = bytearray()
        self._pending = bytearray()
        self._log = log

    def feed(self, data):
        self._pending.extend(data)
        while self._pending:
            try:
                msg = self._mido.parse_all(bytes(self._pending))
            except Exception:
                msg = []
            if not msg:
                return
            for m in msg:
                self._out.send(m)
                self._log("M6->GX", str(m))
            self._pending.clear()

    def read(self, nbytes = None):
        for m in self._in.iter_pending():
            self._buf.extend(m.bytes())
            self._log("GX->M6", str(m))
        n = len(self._buf) if nbytes is None else min(nbytes, len(self._buf))
        data = bytes(self._buf[:n])
        del self._buf[:n]
        return data


def _split_script(text):
    for raw in text.splitlines():
        for line in raw.split("#", 1)[0].split(";"):
            line = line.strip()
            if line:
                yield line


def main():
    parser = argparse.ArgumentParser(description = "PySwitch Mini6 emulator", formatter_class = argparse.RawDescriptionHelpFormatter, epilog = __doc__)
    parser.add_argument("--script", help = "commands separated by ';'")
    parser.add_argument("--script-file", help = "file with one command per line")
    parser.add_argument("--json", action = "store_true", help = "print final state as JSON (for automated checks)")
    parser.add_argument("--quiet", action = "store_true", help = "script mode: only print final state")
    parser.add_argument("--gx-memory", type = int, default = 1, help = "initial GX-100 memory as PC number 1..100")
    parser.add_argument("--no-pc-echo", action = "store_true", help = "GX-100 does not transmit PC after a received PC")
    parser.add_argument("--no-cc-echo", action = "store_true", help = "GX-100 does not transmit CC feedback")
    parser.add_argument("--gx-off", action = "store_true", help = "start with the virtual GX-100 powered off (use 'gx on')")
    parser.add_argument("--gx-latency", type = float, default = 0, help = "GX-100 reply latency in ms (default 0)")
    parser.add_argument("--show-as", action = "store_true", help = "log every Active Sensing byte (hidden by default)")
    parser.add_argument("--midi-port", help = "use a real MIDI port (substring of its name) instead of the virtual GX-100")
    parser.add_argument("--no-color", action = "store_true")
    args = parser.parse_args()

    script = None
    if args.script_file:
        with open(args.script_file) as f:
            script = list(_split_script(f.read()))
    elif args.script:
        script = list(_split_script(args.script))

    emu = Emulator(args)

    if script is not None:
        for line in script:
            mark = len(emu.midi_log)
            if not args.json and not args.quiet:
                print("\n> " + line)
            if not emu.execute(line):
                break
            if not args.json and not args.quiet:
                emu.render(mark)
        if args.json:
            print(json.dumps(emu.state(), indent = 2))
        elif args.quiet:
            emu.render(0)
        return

    print("PySwitch Mini6 emulator — type 'help' for commands, 'quit' to exit.")
    emu.render(0)
    mark = len(emu.midi_log)
    print("> ", end = "", flush = True)
    while True:
        emu.tick()
        ready, _, _ = select.select([sys.stdin], [], [], 0.002)
        if not ready:
            continue
        line = sys.stdin.readline()
        if not line:
            break
        if line.strip() == "help":
            print(__doc__)
        elif not emu.execute(line):
            break
        else:
            emu.render(mark)
            mark = len(emu.midi_log)
        print("> ", end = "", flush = True)


if __name__ == "__main__":
    main()
