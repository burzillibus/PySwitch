"""GX-100 UI actions."""

from micropython import const
from ....controller.actions import Action
from ....controller.callbacks import Callback
from ....colors import Colors
from ....misc import get_current_millis
from .mappings import (
    MAPPING_RX_ACTIVE_SENSING, MAPPING_RX_CURRENT_MEMORY, MAPPING_RX_DT1,
    MAPPING_RX_MEMORY_CHANGE, MAPPING_STOMP_CONTROL_CHANGE, MAPPING_TX_MEMORY_CHANGE,
    GX100_ASSIGN_READ_SIZE, GX100_ASSIGN_SLOTS, GX100_CURRENT_MEMORY,
    GX100_CURRENT_MEMORY_SIZE, gx100_assign_address, gx100_assign_fx_item,
    gx100_fx_item_state_address, gx100_nibbles, gx100_rq1_message, gx100_set_rq1,
)


_MEMORIES_PER_BANK = 4
_MAX_MEMORY = 99  # PC#1..PC#100 map directly to U01-1..U25-4 in FIX mode.


def SHOW_RECEIVED_MEMORY(display = None, color = Colors.LIGHT_GREEN):
    """Show the GX-100 memory selected through an incoming Program Change."""
    return Action({
        "callback": _ReceivedMemoryCallback(color),
        "display": display,
        "useSwitchLeds": False,
    })


class _ReceivedMemoryCallback(Callback):
    def __init__(self, color):
        self._mapping = MAPPING_RX_MEMORY_CHANGE()
        self._color = color
        super().__init__(mappings = [self._mapping])

    def push(self):
        pass

    def release(self):
        pass

    def update_displays(self):
        if not self.action.label:
            return

        if self._mapping.value is None:
            self.action.label.text = "GX-100 RX"
        else:
            # Program Change is zero based on the wire, users normally count 1..128.
            self.action.label.text = "GX PC " + str(self._mapping.value + 1)

        self.action.label.text_color = self._color


def SYNC_GX100_MEMORY(display = None, color = Colors.RED):
    """Request the GX-100 current memory when entering navigation mode."""
    return Action({
        "callback": _SyncMemoryCallback(color),
        "display": display,
        "useSwitchLeds": False,
    })


class _SyncMemoryCallback(Callback):
    def __init__(self, color):
        self._mapping = MAPPING_RX_CURRENT_MEMORY()
        self._memory_feedback = MAPPING_RX_MEMORY_CHANGE()
        self._color = color
        super().__init__(mappings = [self._mapping])

    def init(self, appl, listener = None):
        super().init(appl, listener)
        self._appl = appl

    def update(self):
        # Sync only when NAVI is entered; do not repeatedly poll the GX-100.
        pass

    def push(self):
        self._appl.client.request(self._mapping, self)

    def release(self):
        pass

    def update_displays(self):
        memory = self._mapping.value

        if memory is not None and memory <= _MAX_MEMORY:
            # In MAP SELECT = FIX, zero-based memory and PC values match.
            self._memory_feedback.value = memory

        if not self.action.label:
            return
        if memory is None:
            self.action.label.text = "GX-100 SYNC"
        elif memory <= _MAX_MEMORY:
            self.action.label.text = "GX PC " + str(memory + 1)
        else:
            self.action.label.text = "GX MEM " + str(memory + 1)
        self.action.label.text_color = self._color


def SYNC_GX100_STOMPS(controls):
    """Align the Stomp CC controls with the GX-100 at every memory change and at startup.

    For each CC, the current memory's ASSIGN slots are read (RQ1): the first slot
    with SW ON, SOURCE = that CC and TARGET = EFFECT ON/OFF names the FX Item,
    whose OFF/ON state is then read and shown on the stomp (no CC is sent).
    A CC without such an ASSIGN is shown OFF.

    Runs after a Program Change (received from the GX-100 or published by NAVI),
    at Mini6 startup (current memory read first, retried every 3 s until the
    GX-100 answers) and when the GX-100 Active Sensing resumes after a gap
    (GX-100 switched on while the Mini6 runs). It never polls otherwise.
    """
    return Action({
        "callback": _SyncStompStatesCallback(controls),
        "useSwitchLeds": False,
    })


# Steps of the stomp sync (one RQ1 in flight at a time, so replies never pile
# up in the 64 byte UART / 100 byte MIDI input buffers).
_STEP_IDLE = const(0)
_STEP_MEMORY = const(1)              # RQ1 current memory number
_STEP_ASSIGN = const(2)              # RQ1 ASSIGN slot self._index
_STEP_FX = const(3)                  # RQ1 OFF/ON of FX Item self._index

_REPLY_TIMEOUT_MILLIS = const(500)   # The GX-100 normally answers within a few ms
_REPLY_RETRIES = const(2)            # Resends of an ASSIGN/FX request before giving up
_STARTUP_RETRY_MILLIS = const(3000)  # Current memory request interval until the GX-100 answers
_ACTIVE_SENSING_GAP_MILLIS = const(1000)  # No FE for longer than this = GX-100 was off
_MAX_STALE = const(4)                # Superseded requests remembered


class _SyncStompStatesCallback(Callback):
    def __init__(self, controls):
        self._controls = controls
        self._memory_change = MAPPING_RX_MEMORY_CHANGE()
        self._current_memory = MAPPING_RX_CURRENT_MEMORY()
        self._dt1 = MAPPING_RX_DT1()
        self._active_sensing = MAPPING_RX_ACTIVE_SENSING()
        self._stomps = [MAPPING_STOMP_CONTROL_CHANGE(control) for control in controls]
        self._items = [0] * len(controls)  # FX Item 1..20 per control, 0 = none / done
        self._rq1 = gx100_rq1_message()

        self._step = _STEP_IDLE
        self._index = 0
        self._address = -1           # Packed address of the request in flight
        self._size = 0
        self._stale = []             # Addresses of superseded requests whose replies are still due (oldest first)
        self._sent_at = 0
        self._retries = 0
        self._scan_memory = None     # Memory whose ASSIGNs are being read
        self._need_memory = True     # Current memory unknown (startup / GX-100 not answering)
        self._memory_tried_at = None
        self._last_active_sensing = None

        super().__init__(mappings = [self._memory_change, self._dt1, self._active_sensing])

    def init(self, appl, listener = None):
        super().init(appl, listener)
        self._appl = appl

    def update(self):
        # Called every update interval: only handles timeouts and the startup
        # request. Once synced and while the GX-100 is online nothing is sent.
        now = get_current_millis()

        if self._step != _STEP_IDLE:
            if now - self._sent_at <= _REPLY_TIMEOUT_MILLIS:
                return

            del self._stale[:]
            if self._retries < _REPLY_RETRIES:
                self._retries += 1
                self._send()
                return

            # No answer. A current memory request is repeated below every
            # _STARTUP_RETRY_MILLIS. A failed ASSIGN/FX read is not retried
            # (avoids endless polling if the GX-100 rejects the addresses):
            # the next PC or Active Sensing gap starts a new sync.
            self._step = _STEP_IDLE
            return

        if not self._need_memory:
            return

        # Active Sensing seen before but stopped: the GX-100 is off. Do not
        # poll, its Active Sensing resuming triggers the sync.
        if self._last_active_sensing is not None and now - self._last_active_sensing > _ACTIVE_SENSING_GAP_MILLIS:
            return

        if self._memory_tried_at is None or now - self._memory_tried_at >= _STARTUP_RETRY_MILLIS:
            self._request_memory(now)

    def push(self):
        pass

    def release(self):
        pass

    def update_displays(self):
        # No LED or label of its own; the Stomp actions show the states.
        pass

    def parameter_changed(self, mapping):
        if mapping == self._dt1:
            self._receive_dt1()

        elif mapping == self._active_sensing:
            self._receive_active_sensing()

        elif mapping == self._memory_change:
            memory = mapping.value
            if memory is None:
                return

            # The GX-100 echo of a PC already published by NAVI: that sync is
            # running and its requests were sent after the PC, keep it.
            if self._step >= _STEP_ASSIGN and memory == self._scan_memory:
                return

            self._start_scan(memory)

    def _receive_active_sensing(self):
        now = get_current_millis()
        last = self._last_active_sensing
        self._last_active_sensing = now

        if last is not None and now - last <= _ACTIVE_SENSING_GAP_MILLIS:
            return

        # First FE ever: the startup sync is already running or done.
        if last is None and (self._step != _STEP_IDLE or not self._need_memory):
            return

        # The GX-100 has (re)appeared: read its memory and resync.
        if self._step != _STEP_MEMORY:
            self._request_memory(now)

    def _request_memory(self, now):
        self._supersede()
        self._need_memory = True
        self._memory_tried_at = now
        self._step = _STEP_MEMORY
        self._request(GX100_CURRENT_MEMORY, GX100_CURRENT_MEMORY_SIZE)
        # No fast resends: the startup interval repeats this request.
        self._retries = _REPLY_RETRIES

    def _start_scan(self, memory):
        self._supersede()
        self._need_memory = False
        self._scan_memory = memory
        for index in range(len(self._items)):
            self._items[index] = 0

        self._step = _STEP_ASSIGN
        self._index = 1
        self._request(gx100_assign_address(1), GX100_ASSIGN_READ_SIZE)

    def _supersede(self):
        # A newer sync replaces the running one. The reply of the request in
        # flight still arrives (the GX-100 answers in order); if it has the
        # same address as a new request it must not be taken.
        if self._step != _STEP_IDLE:
            if len(self._stale) >= _MAX_STALE:
                del self._stale[0]
            self._stale.append(self._address)

    def _request(self, address, size):
        self._address = address
        self._size = size
        self._retries = 0
        self._send()

    def _send(self):
        gx100_set_rq1(self._rq1, self._address, self._size)
        self._sent_at = get_current_millis()
        self._appl.client.midi.send(self._rq1)

    def _receive_dt1(self):
        address = self._dt1.address
        if self._stale and address == self._stale[0]:
            del self._stale[0]
            return
        if self._step == _STEP_IDLE or address != self._address:
            return

        data = self._dt1.value
        if self._step == _STEP_MEMORY:
            self._receive_memory(data)
        elif self._step == _STEP_ASSIGN:
            self._receive_assign(data)
        else:
            self._receive_fx_state(data)

    def _receive_memory(self, data):
        memory = gx100_nibbles(data, 0)
        if memory is None:
            return

        self._step = _STEP_IDLE
        self._need_memory = False
        self._current_memory.value = memory

        if memory <= _MAX_MEMORY:
            # Same as a PC received from the GX-100: NAVI, the memory display
            # and this sync (parameter_changed) follow. No MIDI is sent.
            self._appl.client.publish_value(self._memory_change, memory)

        if self._step == _STEP_IDLE:
            self._start_scan(memory)

    def _receive_assign(self, data):
        items = self._items
        for index in range(len(items)):
            if items[index]:
                continue
            fx_item = gx100_assign_fx_item(data, self._controls[index])
            if fx_item:
                items[index] = fx_item
                break

        # Stop early once every control has its FX Item.
        if self._index < GX100_ASSIGN_SLOTS and 0 in items:
            self._index += 1
            self._request(gx100_assign_address(self._index), GX100_ASSIGN_READ_SIZE)
            return

        for index in range(len(items)):
            if not items[index]:
                # No ASSIGN switches an effect with this CC: show OFF.
                self._publish(index, 0)

        self._request_next_fx_state()

    def _receive_fx_state(self, data):
        if not data or data[0] > 1:
            return

        items = self._items
        for index in range(len(items)):
            if items[index] == self._index:
                items[index] = 0
                self._publish(index, 127 if data[0] else 0)

        self._request_next_fx_state()

    def _request_next_fx_state(self):
        for fx_item in self._items:
            if fx_item:
                self._step = _STEP_FX
                self._index = fx_item
                self._request(gx100_fx_item_state_address(fx_item), 1)
                return

        self._step = _STEP_IDLE

    def _publish(self, index, value):
        # Feed the state to the existing CC-based Stomp action. No CC is sent.
        # Publish None first: without CC echo the stomp mapping can still hold
        # the same value as before the user's last toggle, and the Stomp action
        # only re-evaluates its state on a value change. use_internal_state
        # ignores the None itself.
        stomp = self._stomps[index]
        self._appl.client.publish_value(stomp, None)
        self._appl.client.publish_value(stomp, value)


def NAVI_BANK_DOWN(display = None, id = None, enable_callback = None):
    """Select the same patch in the preceding GX-100 bank."""
    return _navi_memory_change(-_MEMORIES_PER_BANK, "Bank -", Colors.RED, display, id, enable_callback)


def NAVI_BANK_UP(display = None, id = None, enable_callback = None):
    """Select the same patch in the following GX-100 bank."""
    return _navi_memory_change(_MEMORIES_PER_BANK, "Bank +", Colors.GREEN, display, id, enable_callback)


def NAVI_PATCH_DOWN(display = None, id = None, enable_callback = None):
    """Select the preceding patch, crossing into the preceding bank when needed."""
    return _navi_memory_change(-1, "Patch -", Colors.RED, display, id, enable_callback)


def NAVI_PATCH_UP(display = None, id = None, enable_callback = None):
    """Select the following patch, crossing into the following bank when needed."""
    return _navi_memory_change(1, "Patch +", Colors.GREEN, display, id, enable_callback)


def NAVI_MODE_INDICATOR(color = Colors.WHITE, id = None, enable_callback = None):
    """An always-lit navigation mode control without sending MIDI."""
    return Action({
        "callback": _NaviIndicatorCallback(color),
        "id": id,
        "useSwitchLeds": True,
        "enableCallback": enable_callback,
    })


def _navi_memory_change(delta, text, color, display, id, enable_callback):
    return Action({
        "callback": _NaviMemoryChangeCallback(delta, text, color),
        "display": display,
        "id": id,
        "useSwitchLeds": True,
        "enableCallback": enable_callback,
    })


class _NaviMemoryChangeCallback(Callback):
    def __init__(self, delta, text, color):
        self._memory = MAPPING_RX_CURRENT_MEMORY()
        self._pc_memory = MAPPING_RX_MEMORY_CHANGE()
        self._memory_select = MAPPING_TX_MEMORY_CHANGE()
        self._delta = delta
        self._text = text
        self._color = color
        super().__init__(mappings = [self._memory, self._pc_memory])

    def init(self, appl, listener = None):
        super().init(appl, listener)
        self._appl = appl

    def update(self):
        # The base Callback requests all mappings on every tick, which would
        # poll the GX-100 with RQ1 constantly. The current memory is read only
        # by SYNC_GX100_MEMORY when NAVI is entered; afterwards Program Changes
        # keep it up to date (see parameter_changed).
        pass

    def parameter_changed(self, mapping):
        if mapping == self._pc_memory and self._pc_memory.value is not None:
            # A memory selected on the GX-100 itself replaces the RQ1 value.
            self._memory.value = self._pc_memory.value
        super().parameter_changed(mapping)

    def push(self):
        current = self._memory.value
        if current is None:
            current = self._pc_memory.value
            if current is None:
                return

        target = _clamp(current + self._delta, 0, _MAX_MEMORY)
        # Keep locally selected memory in sync until GX-100 feedback arrives.
        self._memory.value = target
        self._appl.client.set(self._memory_select, target)

        # Publish the selection as if the GX-100 had echoed the PC, so the
        # memory display and the stomp sync follow even without PC echo.
        # No MIDI message is sent by this.
        self._appl.client.publish_value(self._pc_memory, target)

    def release(self):
        pass

    def update_displays(self):
        self.action.switch_color = self._color
        self.action.switch_brightness = 0.30
        if self.action.label:
            self.action.label.text = self._text
            self.action.label.text_color = self._color


class _NaviIndicatorCallback(Callback):
    def __init__(self, color):
        self._color = color
        super().__init__()

    def push(self):
        pass

    def release(self):
        pass

    def update_displays(self):
        self.action.switch_color = self._color
        self.action.switch_brightness = 0.30


def _clamp(value, minimum, maximum):
    if value < minimum:
        return minimum
    if value > maximum:
        return maximum
    return value
