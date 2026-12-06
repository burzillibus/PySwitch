"""A small byte-level model of a BOSS GX-100 on the other end of the DIN cable.

What it does:
  * Listens on MIDI channel 1 only (status nibble 0), so a firmware sending
    on the wrong channel is visibly ignored.
  * Program Change 0..99  -> selects memory U01-1..U25-4 (MAP SELECT = FIX).
    Echoes the PC back (MEMORY MIDI TX), like the real unit configured per README.
  * Control Change 64..67 -> ON/OFF of FX Item 1..4 in the current memory
    (ASSIGN). Echoes the CC back when `cc_echo` is on.
  * Roland SysEx RQ1 (model 00 00 00 00 0B, device 0x10):
        00 00 00 00 / size 4  -> DT1 current memory as four 4-bit digits
        10 00 xx 01 / size 1  -> DT1 FX Item ON/OFF state
"""

_ROLAND = 0x41
_DEVICE = 0x10
_MODEL = [0x00, 0x00, 0x00, 0x00, 0x0B]
_RQ1, _DT1 = 0x11, 0x12
_MAX_MEMORY = 99
_FX_ITEMS = 20


def memory_name(memory):
    return "U%02d-%d" % (memory // 4 + 1, memory % 4 + 1)


def _checksum(values):
    return (-sum(values)) % 0x80


class VirtualGX100:
    def __init__(self, memory = 0, channel = 0, pc_echo = True, cc_echo = True, log = None):
        self.memory = memory
        self.channel = channel
        self.pc_echo = pc_echo
        self.cc_echo = cc_echo
        self.fx = {}               # memory -> [0/1] * _FX_ITEMS
        self._rx = bytearray()     # bytes received from the Mini6, not yet parsed
        self._tx = bytearray()     # bytes waiting to be read by the Mini6
        self._log = log or (lambda direction, text: None)

    # ----------------------------------------------------------- wire interface
    def feed(self, data):
        """Bytes written by the Mini6 MIDI OUT."""
        self._rx.extend(data)
        self._parse()

    def read(self, nbytes = None):
        """Bytes the Mini6 MIDI IN reads."""
        n = len(self._tx) if nbytes is None else min(nbytes, len(self._tx))
        data = bytes(self._tx[:n])
        del self._tx[:n]
        return data

    # ----------------------------------------------------------- front panel
    def select_memory(self, memory, from_panel = True):
        self.memory = max(0, min(_MAX_MEMORY, memory))
        if from_panel or self.pc_echo:
            self._send([0xC0 | self.channel, self.memory], "PC %d (%s)" % (self.memory + 1, memory_name(self.memory)))

    def toggle_fx(self, item, from_panel = True):
        states = self._fx_states()
        states[item - 1] ^= 1
        if (from_panel or self.cc_echo) and 1 <= item <= 4:
            cc = 63 + item
            self._send([0xB0 | self.channel, cc, 127 if states[item - 1] else 0],
                       "CC %d=%d" % (cc, 127 if states[item - 1] else 0))

    def state_text(self):
        on = [str(i + 1) for i, s in enumerate(self._fx_states()[:4]) if s]
        return "%s (PC %d)  FX on: %s" % (memory_name(self.memory), self.memory + 1, ",".join(on) or "-")

    # ----------------------------------------------------------- internals
    def _fx_states(self):
        return self.fx.setdefault(self.memory, [0] * _FX_ITEMS)

    def _send(self, data, text):
        self._tx.extend(data)
        self._log("GX->M6", text + "   [" + " ".join("%02X" % b for b in data) + "]")

    def _parse(self):
        buf = self._rx
        while buf:
            status = buf[0]
            if status < 0x80:                     # stray data byte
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
            if 64 <= cc <= 67:
                item = cc - 63
                want = 1 if value >= 64 else 0
                if self._fx_states()[item - 1] != want:
                    self.toggle_fx(item, from_panel = False)
                elif self.cc_echo:
                    self._send([0xB0 | self.channel, cc, value], "CC %d=%d" % (cc, value))
        else:
            self._log("M6->GX", "unhandled   [%s]" % hexs)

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
        if address == [0, 0, 0, 0]:
            m = self.memory
            self._dt1(address, [(m >> 12) & 0xF, (m >> 8) & 0xF, (m >> 4) & 0xF, m & 0xF],
                      "current memory %s" % memory_name(m))
        elif address[0] == 0x10 and address[1] == 0x00 and address[3] == 0x01 and address[2] >= 0x11 and (address[2] - 0x11) % 2 == 0:
            item = (address[2] - 0x11) // 2 + 1
            if item <= _FX_ITEMS:
                self._dt1(address, [self._fx_states()[item - 1]], "FX Item %d state" % item)

    def _dt1(self, address, data, text):
        payload = [_ROLAND, _DEVICE] + _MODEL + [_DT1] + address + data + [_checksum(address + data)]
        self._send([0xF0] + payload + [0xF7], "DT1 " + text)
