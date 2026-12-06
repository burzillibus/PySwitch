"""A small byte-level model of a BOSS GX-100 on the other end of the DIN cable.

What it does:
  * Listens on MIDI channel 1 only (status nibble 0), so a firmware sending
    on the wrong channel is visibly ignored.
  * Program Change 0..99  -> selects memory U01-1..U25-4 (MAP SELECT = FIX).
    Echoes the PC back (MEMORY MIDI TX), like the real unit configured per README.
  * Control Change -> applied through the current memory's ASSIGN slots
    (SW ON, SOURCE = that CC, TARGET 1 = EFFECT ON/OFF of TARGET_FX_ITEM):
    value >= 64 switches the FX Item on, < 64 off. Echoes the CC when `cc_echo`.
  * Roland SysEx RQ1 (model 00 00 00 00 0B, device 0x10):
        00 00 00 00 / size 4        -> DT1 current memory as four 4-bit digits
        10 xx xx xx / any size      -> DT1 bytes of the temporary memory
                                       (ASSIGN 1..20, FX Items 1..20, ...),
                                       held as one byte map per memory
  * Active Sensing (FE) every 250 ms while powered on. `power_off()` stops
    replies and Active Sensing; `power_on()` resumes them (memory kept, no PC).

Addresses follow the GX-100 MIDI Implementation v1.10 (see
content/lib/pyswitch/clients/boss/gx100/mappings.py).
"""

import time

_ROLAND = 0x41
_DEVICE = 0x10
_MODEL = [0x00, 0x00, 0x00, 0x00, 0x0B]
_RQ1, _DT1 = 0x11, 0x12
_MAX_MEMORY = 99
_FX_ITEMS = 20
_ASSIGN_SLOTS = 20
_ACTIVE_SENSING_SECONDS = 0.25

# Temporary memory 10 00 00 00: the byte map covers 10 00 00 00 .. 10 00 38 7F
# (index = 3rd address byte * 128 + 4th address byte).
_TEMP_SIZE = 0x39 * 128

# ASSIGN block offsets
_SW, _FX_ITEM, _TARGET, _SOURCE, _MODE = 0x00, 0x01, 0x02, 0x0E, 0x0F
TARGET_ON_OFF = 1
TOGGLE, MOMENT = 0, 1


def memory_name(memory):
    return "U%02d-%d" % (memory // 4 + 1, memory % 4 + 1)


def assign_offset(slot):
    """Byte map index of ASSIGN slot 1..20."""
    n = slot - 1
    return (0x02 + n // 2) * 128 + (0x40 if n % 2 else 0x00)


def fx_offset(item):
    """Byte map index of FX Item 1..20 (offset 00 TYPE, 01 OFF/ON)."""
    return (0x11 + 2 * (item - 1)) * 128


def cc_to_source(cc):
    if 64 <= cc <= 95:
        return cc - 12
    if 1 <= cc <= 31:
        return cc + 20
    return None


def source_to_cc(source):
    if 52 <= source <= 83:
        return source + 12
    if 21 <= source <= 51:
        return source - 20
    return None


def _checksum(values):
    return (-sum(values)) % 0x80


def _unpack(values):
    """Four 7-bit bytes -> int."""
    out = 0
    for v in values:
        out = (out << 7) | v
    return out


# Default ASSIGNs: memory -> list of (slot, cc, fx_item, target, sw); FX Items on.
# Documented in README.md (emulator).
_DEFAULT_ASSIGNS = {
    0: [(1, 64, 3, TARGET_ON_OFF, 1), (2, 65, 5, TARGET_ON_OFF, 1), (3, 66, 7, TARGET_ON_OFF, 1)],
    1: [(1, 65, 6, TARGET_ON_OFF, 0),   # SW OFF: must be ignored
        (5, 67, 4, TARGET_ON_OFF, 1), (9, 64, 1, TARGET_ON_OFF, 1), (12, 66, 2, TARGET_ON_OFF, 1)],
    2: [(1, 64, 1, 2, 1),               # CC 64 -> FX 1 parameter (not ON/OFF)
        (2, 65, 2, TARGET_ON_OFF, 1), (3, 66, 3, TARGET_ON_OFF, 1), (4, 67, 4, TARGET_ON_OFF, 1)],
}
_DEFAULT_FX_ON = {
    0: [3, 7],
    1: [2, 4],
    2: [1, 2, 4],
}


class VirtualGX100:
    def __init__(self, memory = 0, channel = 0, pc_echo = True, cc_echo = True, log = None,
                 powered = True, show_as = False, latency = 0.0, clock = time.monotonic):
        self.memory = memory
        self.channel = channel
        self.pc_echo = pc_echo
        self.cc_echo = cc_echo
        self.powered = powered
        self.show_as = show_as
        self.latency = latency     # seconds until a transmitted message reaches the Mini6
        self.active_sensing_sent = 0
        self._clock = clock
        self._last_as = None
        self.temp = {}             # memory -> bytearray byte map of the temporary memory
        self._rx = bytearray()     # bytes received from the Mini6, not yet parsed
        self._tx = bytearray()     # bytes waiting to be read by the Mini6
        self._delayed = []         # (time, bytes) not yet on the wire (latency)
        self._log = log or (lambda direction, text: None)

    # ----------------------------------------------------------- wire interface
    def feed(self, data):
        """Bytes written by the Mini6 MIDI OUT."""
        if not self.powered:
            self._log("M6->GX", "(GX-100 off, ignored)   [" + " ".join("%02X" % b for b in data) + "]")
            return
        self._rx.extend(data)
        self._parse()

    def read(self, nbytes = None):
        """Bytes the Mini6 MIDI IN reads."""
        if self._delayed:
            now = self._clock()
            while self._delayed and self._delayed[0][0] <= now:
                self._tx.extend(self._delayed.pop(0)[1])
        self._active_sensing()
        n = len(self._tx) if nbytes is None else min(nbytes, len(self._tx))
        data = bytes(self._tx[:n])
        del self._tx[:n]
        return data

    # ----------------------------------------------------------- front panel
    def power_off(self):
        self.powered = False
        self._rx.clear()
        self._tx.clear()
        self._delayed = []
        self._log("GX", "power OFF (no replies, no Active Sensing)")

    def power_on(self):
        if self.powered:
            return
        self.powered = True
        self._last_as = None
        self._log("GX", "power ON (memory %s, Active Sensing resumes, no PC sent)" % memory_name(self.memory))

    def select_memory(self, memory, from_panel = True):
        self.memory = max(0, min(_MAX_MEMORY, memory))
        if from_panel or self.pc_echo:
            self._send([0xC0 | self.channel, self.memory], "PC %d (%s)" % (self.memory + 1, memory_name(self.memory)))

    def toggle_fx(self, item, from_panel = True):
        """Panel toggles FX Item `item`; CCs ASSIGNed to its ON/OFF are transmitted."""
        temp = self._temp()
        temp[fx_offset(item) + 1] ^= 1
        on = temp[fx_offset(item) + 1]
        if from_panel or self.cc_echo:
            for cc in self._ccs_for_item(item):
                self._send([0xB0 | self.channel, cc, 127 if on else 0], "CC %d=%d" % (cc, 127 if on else 0))

    def set_assign(self, slot, cc, fx_item, target = TARGET_ON_OFF, sw = 1, mode = TOGGLE, memory = None):
        """Write ASSIGN `slot` of `memory` (default current). fx_item 0 disables the slot."""
        temp = self._temp(memory)
        base = assign_offset(slot)
        temp[base + _SW] = 1 if (sw and fx_item) else 0
        temp[base + _FX_ITEM] = max(0, fx_item - 1)
        for i in range(4):
            temp[base + _TARGET + i] = (target >> (12 - 4 * i)) & 0x0F
        temp[base + _SOURCE] = cc_to_source(cc) or 0
        temp[base + _MODE] = mode

    def assigns(self, memory = None):
        """[(slot, cc, fx_item, target, sw)] for the slots with a CC source."""
        temp = self._temp(memory)
        out = []
        for slot in range(1, _ASSIGN_SLOTS + 1):
            base = assign_offset(slot)
            cc = source_to_cc(temp[base + _SOURCE])
            if cc is None:
                continue
            target = _unpack_nibbles(temp[base + _TARGET:base + _TARGET + 4])
            out.append((slot, cc, temp[base + _FX_ITEM] + 1, target, temp[base + _SW]))
        return out

    def cc_item(self, cc, memory = None):
        """FX Item whose ON/OFF `cc` switches (first matching slot), or None."""
        for slot, slot_cc, item, target, sw in self.assigns(memory):
            if sw and slot_cc == cc and target == TARGET_ON_OFF:
                return item
        return None

    def fx_on(self, item, memory = None):
        return bool(self._temp(memory)[fx_offset(item) + 1])

    def state_text(self):
        parts = []
        for cc in (64, 65, 66, 67):
            item = self.cc_item(cc)
            parts.append("CC%d:%s" % (cc, "-" if item is None else "FX%d %s" % (item, "on" if self.fx_on(item) else "off")))
        on = [str(i) for i in range(1, _FX_ITEMS + 1) if self.fx_on(i)]
        return "%s%s (PC %d)  %s  FX on: %s" % (
            "" if self.powered else "[OFF] ", memory_name(self.memory), self.memory + 1,
            " ".join(parts), ",".join(on) or "-")

    # ----------------------------------------------------------- internals
    def _temp(self, memory = None):
        memory = self.memory if memory is None else memory
        temp = self.temp.get(memory)
        if temp is None:
            temp = self.temp[memory] = bytearray(_TEMP_SIZE)
            self._load_defaults(memory, temp)
        return temp

    def _load_defaults(self, memory, temp):
        for item in range(1, _FX_ITEMS + 1):
            temp[fx_offset(item)] = item          # some non-zero TYPE
        if memory in _DEFAULT_ASSIGNS:
            assigns = _DEFAULT_ASSIGNS[memory]
            fx_on = _DEFAULT_FX_ON[memory]
        else:
            # Other memories: slots 1..4 = CC 64..67 -> FX Item (3*m + i) % 20 + 1,
            # on when (m + i) % 3 != 0.
            assigns, fx_on = [], []
            for i in range(4):
                item = (3 * memory + i) % _FX_ITEMS + 1
                assigns.append((i + 1, 64 + i, item, TARGET_ON_OFF, 1))
                if (memory + i) % 3:
                    fx_on.append(item)
        for slot, cc, item, target, sw in assigns:
            self.set_assign(slot, cc, item, target, sw, memory = memory)
        for item in fx_on:
            temp[fx_offset(item) + 1] = 1

    def _ccs_for_item(self, item):
        return sorted(set(cc for slot, cc, fx, target, sw in self.assigns()
                          if sw and fx == item and target == TARGET_ON_OFF))

    def _active_sensing(self):
        if not self.powered:
            return
        now = self._clock()
        if self._last_as is not None and now - self._last_as < _ACTIVE_SENSING_SECONDS:
            return
        self._last_as = now
        self.active_sensing_sent += 1
        # Appended after complete messages only: the model never splits a SysEx.
        self._tx.append(0xFE)
        if self.show_as:
            self._log("GX->M6", "Active Sensing   [FE]")

    def _send(self, data, text):
        if not self.powered:
            return
        if self.latency > 0:
            self._delayed.append((self._clock() + self.latency, bytes(data)))
        else:
            self._tx.extend(data)
        self._log("GX->M6", text + "   [" + " ".join("%02X" % b for b in data) + "]")

    def _parse(self):
        buf = self._rx
        while buf:
            status = buf[0]
            if status < 0x80 or status >= 0xF8:   # stray data byte / real time
                del buf[0]
                continue
            if status == 0xF0:
                end = buf.find(0xF7)
                if end < 0:
                    return
                msg = bytes(buf[:end + 1])
                del buf[:end + 1]
                self._on_sysex(msg)
                continue
            kind = status & 0xF0
            length = {0xC0: 2, 0xD0: 2}.get(kind, 3)
            if len(buf) < length:
                return
            msg = bytes(buf[:length])
            del buf[:length]
            self._on_channel_message(msg)

    def _on_channel_message(self, msg):
        hexs = " ".join("%02X" % b for b in msg)
        kind, channel = msg[0] & 0xF0, msg[0] & 0x0F
        if channel != self.channel:
            self._log("M6->GX", "IGNORED (channel %d, GX listens on %d)   [%s]" % (channel + 1, self.channel + 1, hexs))
            return

        if kind == 0xC0:
            self._log("M6->GX", "PC %d   [%s]" % (msg[1] + 1, hexs))
            if msg[1] <= _MAX_MEMORY:
                self.select_memory(msg[1], from_panel = False)
        elif kind == 0xB0:
            cc, value = msg[1], msg[2]
            self._log("M6->GX", "CC %d=%d   [%s]" % (cc, value, hexs))
            self._apply_cc(cc, value)
            if self.cc_echo:
                self._send([0xB0 | self.channel, cc, value], "CC %d=%d" % (cc, value))
        else:
            self._log("M6->GX", "unhandled   [%s]" % hexs)

    def _apply_cc(self, cc, value):
        source = cc_to_source(cc)
        temp = self._temp()
        used = False
        for slot in range(1, _ASSIGN_SLOTS + 1):
            base = assign_offset(slot)
            if not temp[base + _SW] or source is None or temp[base + _SOURCE] != source:
                continue
            used = True
            item = temp[base + _FX_ITEM] + 1
            target = _unpack_nibbles(temp[base + _TARGET:base + _TARGET + 4])
            if target != TARGET_ON_OFF:
                self._log("GX", "ASSIGN %d: CC %d -> FX %d target %d (not ON/OFF), no effect switched" % (slot, cc, item, target))
                continue
            # TOGGLE as driven by the Mini6 (127/0): >= 64 on, < 64 off. MOMENT: same.
            temp[fx_offset(item) + 1] = 1 if value >= 64 else 0
            self._log("GX", "ASSIGN %d: CC %d -> FX %d %s" % (slot, cc, item, "ON" if value >= 64 else "OFF"))
        if not used:
            self._log("GX", "CC %d: no ASSIGN in %s" % (cc, memory_name(self.memory)))

    def _on_sysex(self, msg):
        hexs = " ".join("%02X" % b for b in msg)
        body = list(msg[1:-1])
        if len(body) < 16 or body[0] != _ROLAND or body[1] != _DEVICE or body[2:7] != _MODEL or body[7] != _RQ1:
            self._log("M6->GX", "SysEx (not a GX-100 RQ1)   [%s]" % hexs)
            return

        address, size, cs = body[8:12], body[12:16], body[16] if len(body) > 16 else None
        if cs != _checksum(address + size):
            self._log("M6->GX", "RQ1 BAD CHECKSUM   [%s]" % hexs)
            return

        self._log("M6->GX", "RQ1 addr %s size %s" % (bytes(address).hex(" "), bytes(size).hex(" ")))
        n = _unpack(size)
        if address == [0, 0, 0, 0]:
            m = self.memory
            self._dt1(address, [(m >> 12) & 0xF, (m >> 8) & 0xF, (m >> 4) & 0xF, m & 0xF][:max(1, n)],
                      "current memory %s" % memory_name(m))
        elif address[0] == 0x10 and address[1] == 0x00:
            start = address[2] * 128 + address[3]
            if n < 1 or start + n > _TEMP_SIZE:
                self._log("GX", "RQ1 outside the modelled temporary memory, no reply")
                return
            self._dt1(address, list(self._temp()[start:start + n]), _describe(address, n))
        else:
            self._log("GX", "RQ1 address not modelled, no reply")

    def _dt1(self, address, data, text):
        payload = [_ROLAND, _DEVICE] + _MODEL + [_DT1] + address + data + [_checksum(address + data)]
        self._send([0xF0] + payload + [0xF7], "DT1 " + text)


def _unpack_nibbles(values):
    out = 0
    for v in values:
        out = (out << 4) | (v & 0x0F)
    return out


def _describe(address, size):
    c, d = address[2], address[3]
    if 0x02 <= c <= 0x0B and d in (0x00, 0x40):
        return "ASSIGN %d (%d bytes)" % ((c - 0x02) * 2 + (1 if d else 0) + 1, size)
    if 0x11 <= c <= 0x37 and (c - 0x11) % 2 == 0:
        item = (c - 0x11) // 2 + 1
        if d == 0x01 and size == 1:
            return "FX Item %d state" % item
        return "FX Item %d +%02X (%d bytes)" % (item, d, size)
    return "temp %02X %02X (%d bytes)" % (c, d, size)
