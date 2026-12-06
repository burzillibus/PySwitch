"""CPython stand-ins for the CircuitPython modules used by the Mini6 firmware.

`install(bus)` must be called before anything from `content/` is imported.
It wires the fake GPIO switches and the fake DIN UART to the given `HardwareBus`.
"""

import gc as _gc
import sys
from pathlib import Path
from types import ModuleType

REPO = Path(__file__).resolve().parents[2]
CONTENT = REPO / "content"
CONTENT_LIB = CONTENT / "lib"
# Pure-Python adafruit_midi (the copy in content/lib is compiled .mpy only).
WEB_PY = REPO / "web" / "htdocs" / "python"


class HardwareBus:
    """Shared state between the fake hardware and the emulator front-end."""

    def __init__(self):
        self.pressed = set()   # GPIO numbers currently held down
        self.uart = None       # FakeUART instance, created by the firmware
        self.peer = None       # object with feed(bytes) / read() -> bytes (virtual GX-100 or real port)
        self.pixels = None     # list of (r, g, b)
        self.root_group = None # displayio root group shown on the TFT


def _module(name, **attrs):
    mod = ModuleType(name)
    for key, value in attrs.items():
        setattr(mod, key, value)
    sys.modules[name] = mod
    return mod


def install(bus):
    for path in (CONTENT_LIB, WEB_PY, CONTENT):
        sys.path.insert(0, str(path))
    # Final order: content, web/htdocs/python (adafruit_midi), content/lib

    # gc / micropython ------------------------------------------------------
    _gc.mem_free = lambda: 200 * 1024
    _gc.mem_alloc = lambda: 0
    _module("micropython", const = lambda value: value)

    # board -------------------------------------------------------------------
    board = _module("board")
    for i in range(30):
        setattr(board, "GP" + str(i), i)

    # digitalio: footswitches (pull-up, pressed = False) ----------------------
    class DigitalInOut:
        def __init__(self, port):
            self.port = port
            self.direction = None
            self.pull = None

        @property
        def value(self):
            return self.port not in bus.pressed

    _module("digitalio",
            DigitalInOut = DigitalInOut,
            Direction = type("Direction", (), {"INPUT": 0, "OUTPUT": 1}),
            Pull = type("Pull", (), {"UP": 1, "DOWN": 2}))

    # busio: DIN MIDI UART ----------------------------------------------------
    class FakeUART:
        def __init__(self, rx, tx, baudrate = 31250, timeout = 0.001):
            self.rx, self.tx, self.baudrate = rx, tx, baudrate
            bus.uart = self

        def write(self, buf, length = None):
            data = bytes(buf[:length] if length is not None else buf)
            if bus.peer:
                bus.peer.feed(data)
            return len(data)

        def read(self, nbytes = None):
            data = bus.peer.read(nbytes) if bus.peer else b""
            return data or None

    class FakeSPI:
        def __init__(self, *args, **kwargs):
            pass

    _module("busio", UART = FakeUART, SPI = FakeSPI)
    _module("usb_midi", ports = [None, None])

    # displayio / text / shapes -----------------------------------------------
    class Group(list):
        def __init__(self, x = 0, y = 0, scale = 1):
            super().__init__()
            self.x, self.y, self.scale = x, y, scale

    _module("displayio", Group = Group, release_displays = lambda: None)
    _module("busdisplay", BusDisplay = object)
    _module("fourwire", FourWire = object)

    class Label:
        def __init__(self, font = None, anchor_point = None, anchored_position = None,
                     text = "", color = None, line_spacing = None, scale = 1, **kwargs):
            self.font = font
            self.anchor_point = anchor_point
            self.anchored_position = anchored_position or (0, 0)
            self.text = text
            self.color = color
            self.line_spacing = line_spacing
            self.scale = scale

    def wrap_text_to_pixels(string, max_width, font = None, indent0 = "", indent1 = ""):
        char_w = max(1, (font.size if font else 20) // 2)
        per_line = max(1, int(max_width // char_w))
        lines, line = [], ""
        for word in string.split():
            candidate = (line + " " + word).strip()
            if len(candidate) > per_line and line:
                lines.append(line)
                line = word
            else:
                line = candidate
        if line:
            lines.append(line)
        return lines

    text_pkg = _module("adafruit_display_text", wrap_text_to_pixels = wrap_text_to_pixels)
    text_pkg.label = _module("adafruit_display_text.label", Label = Label)

    class Rect:
        def __init__(self, x = 0, y = 0, width = 0, height = 0, fill = None, **kwargs):
            self.x, self.y, self.width, self.height, self.fill = x, y, width, height, fill

    shapes = _module("adafruit_display_shapes")
    shapes.rect = _module("adafruit_display_shapes.rect", Rect = Rect)

    _module("adafruit_bitmap_font", bitmap_font = None)
    _module("adafruit_misc")
    _module("adafruit_misc.neopixel", NeoPixel = object)
    _module("adafruit_misc.adafruit_st7789", ST7789 = object)


class FakeFont:
    def __init__(self, path):
        import re
        nums = re.findall(r"\d+", path or "")
        self.path = path
        self.size = int(nums[0]) if nums else 20


class FakeFontLoader:
    def get(self, path):
        return FakeFont(path)


class FakeTFT:
    def __init__(self, bus):
        self._bus = bus

    @property
    def root_group(self):
        return self._bus.root_group

    @root_group.setter
    def root_group(self, group):
        self._bus.root_group = group


class FakeDisplayDriver:
    def __init__(self, bus, width = 240, height = 240):
        self.width, self.height = width, height
        self.tft = FakeTFT(bus)

    def init(self):
        pass


class FakeLedDriver:
    def __init__(self, bus):
        self._bus = bus
        self.leds = None

    def init(self, num_leds):
        self.leds = [(0, 0, 0)] * num_leds
        self._bus.pixels = self.leds
