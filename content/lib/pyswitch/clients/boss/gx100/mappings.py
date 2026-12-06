"""Mappings for messages transmitted by a BOSS GX-100.

The GX-100 sends a Program Change when a memory is selected (when MEMORY
MIDI is enabled), and can send Control Changes from its ASSIGN settings.
Use these mappings with a callback to react to messages received by PySwitch.
"""

from micropython import const
from ....controller.client import ClientParameterMapping
from adafruit_midi.control_change import ControlChange
from adafruit_midi.program_change import ProgramChange
from adafruit_midi.system_exclusive import SystemExclusive


##############################################################################################################################################
# GX-100 SysEx address map, taken from the BOSS GX-100 MIDI Implementation v1.10.
# Firmware 2.00 may move or resize these blocks: every address, offset and value
# used by the stomp sync is kept here so it can be checked in one place.
##############################################################################################################################################

_GX100_DEVICE_ID = 0x10
_GX100_MODEL_ID = [0x00, 0x00, 0x00, 0x00, 0x0B]
_GX100_RQ1 = 0x11
_GX100_DT1 = 0x12
_CURRENT_MEMORY_ADDRESS = [0x00, 0x00, 0x00, 0x00]
_TEMPORARY_MEMORY_ADDRESS = [0x10, 0x00, 0x00, 0x00]
_MAX_FX_ITEMS = 20

# Addresses below are packed as one int, 7 bits per address byte:
# (a << 21) | (b << 14) | (c << 7) | d. Sizes use the same packing.
GX100_CURRENT_MEMORY = const(0x00000000)      # 00 00 00 00, 4 nibbles
GX100_CURRENT_MEMORY_SIZE = const(4)

# Temporary memory 10 00 00 00:
#   ASSIGN n (1..20) at 10 00 (02 + (n-1)//2) (00 or 40), block size 2D
#   FX Item n (1..20) at 10 00 (11 + 2*(n-1)) 00, offset 01 = OFF/ON
GX100_ASSIGN_SLOTS = const(20)
GX100_ASSIGN_READ_SIZE = const(0x0F)          # SW .. SOURCE, the rest is not needed
_ASSIGN_SW = const(0x00)                      # 0 OFF, 1 ON
_ASSIGN_TARGET_FX_ITEM = const(0x01)          # 0..19 = FX Item 1..20
_ASSIGN_TARGET = const(0x02)                  # 4 nibbles, index into the target table
_ASSIGN_SOURCE = const(0x0E)                  # 21..51 = CC#1..31, 52..83 = CC#64..95
_TARGET_EFFECT_ON_OFF = const(1)              # "EFFECT ON/OFF" of TARGET_FX_ITEM


def MAPPING_RX_MEMORY_CHANGE():
    """Receive the Program Change transmitted for a GX-100 memory change."""
    return ClientParameterMapping.get(
        name = "BOSS GX-100 memory change",
        response = ProgramChange(0)
    )


def MAPPING_TX_MEMORY_CHANGE():
    """Select a GX-100 memory with a Program Change."""
    return ClientParameterMapping.get(
        name = "BOSS GX-100 memory select",
        set = ProgramChange(0)
    )


def MAPPING_RX_CURRENT_MEMORY():
    """Read the GX-100's current memory number through its RQ1 SysEx command."""
    name = "BOSS GX-100 current memory"
    for mapping in ClientParameterMapping._mappings:
        if mapping.name == name:
            return mapping

    mapping = _CurrentMemoryMapping(name)
    ClientParameterMapping._mappings.append(mapping)
    return mapping


def MAPPING_RX_FX_ITEM_STATE(fx_item):
    """Read the ON/OFF state of an FX Item in the current GX-100 memory."""
    if fx_item < 1 or fx_item > _MAX_FX_ITEMS:
        raise ValueError("GX-100 FX Item must be in range 1.." + str(_MAX_FX_ITEMS))

    name = "BOSS GX-100 FX Item " + str(fx_item) + " state"
    for mapping in ClientParameterMapping._mappings:
        if mapping.name == name:
            return mapping

    # MemoryFxItem 1 starts at 10 00 11 00. Each following item is 0x0200
    # bytes later; offset 01 is its documented OFF/ON parameter.
    address = list(_TEMPORARY_MEMORY_ADDRESS)
    address[2] = 0x11 + ((fx_item - 1) * 2)
    address[3] = 0x01
    mapping = _FxItemStateMapping(name, address)
    ClientParameterMapping._mappings.append(mapping)
    return mapping


class _CurrentMemoryMapping(ClientParameterMapping):
    def __init__(self, name):
        # RQ1: address 00 00 00 00, size 00 00 00 04. The checksum is 7C.
        request = _roland_rq1(_CURRENT_MEMORY_ADDRESS, [0x00, 0x00, 0x00, 0x04])
        response = _roland_dt1_template(_CURRENT_MEMORY_ADDRESS)
        super().__init__(
            name = name,
            create_key = ClientParameterMapping,
            request = request,
            response = response,
        )

    def parse(self, midi_message):
        data = _roland_dt1_data(midi_message, _CURRENT_MEMORY_ADDRESS)
        if not data or len(data) < 4:
            return False

        digits = data[:4]
        for digit in digits:
            if digit > 0x0F:
                return False

        # The GX-100 stores the current memory number as four 4-bit digits.
        self.value = (digits[0] << 12) + (digits[1] << 8) + (digits[2] << 4) + digits[3]
        return True


class _FxItemStateMapping(ClientParameterMapping):
    def __init__(self, name, address):
        self._address = address
        super().__init__(
            name = name,
            create_key = ClientParameterMapping,
            request = _roland_rq1(address, [0x00, 0x00, 0x00, 0x01]),
            response = _roland_dt1_template(address),
        )

    def parse(self, midi_message):
        data = _roland_dt1_data(midi_message, self._address)
        if not data or data[0] > 1:
            return False

        self.value = data[0]
        return True


def _roland_rq1(address, size):
    checksum = (-(sum(address) + sum(size))) % 0x80
    return SystemExclusive(
        manufacturer_id = [0x41],
        data = [_GX100_DEVICE_ID] + _GX100_MODEL_ID + [_GX100_RQ1] + address + size + [checksum]
    )


def _roland_dt1_template(address):
    return SystemExclusive(
        manufacturer_id = [0x41],
        data = [_GX100_DEVICE_ID] + _GX100_MODEL_ID + [_GX100_DT1] + address
    )


def _roland_dt1_data(midi_message, address):
    if not isinstance(midi_message, SystemExclusive):
        return None
    if len(midi_message.manufacturer_id) != 1 or midi_message.manufacturer_id[0] != 0x41:
        return None

    data = midi_message.data
    header = [_GX100_DEVICE_ID] + _GX100_MODEL_ID + [_GX100_DT1]
    if len(data) < 12:
        return None
    for index in range(7):
        if data[index] != header[index]:
            return None
    for index in range(4):
        if data[7 + index] != address[index]:
            return None

    # Exclude the Roland checksum at the end.
    return data[11:-1]


def MAPPING_RX_ASSIGN_CONTROL_CHANGE(control):
    """Receive a Control Change configured in one of the GX-100 ASSIGN slots."""
    if control < 0 or control > 127:
        raise ValueError("GX-100 Control Change number must be in range 0..127")

    return ClientParameterMapping.get(
        name = "BOSS GX-100 ASSIGN CC " + str(control),
        response = ControlChange(control, 0)
    )

def MAPPING_STOMP_CONTROL_CHANGE(control):
    """A latched GX-100 stomp control using a configured ASSIGN CC number."""
    if control < 64 or control > 95:
        raise ValueError("GX-100 stomp CC number must be in range 64..95")

    return ClientParameterMapping.get(
        name = "BOSS GX-100 stomp CC " + str(control),
        set = ControlChange(control, 0),
        response = ControlChange(control, 0)
    )

def MAPPING_NAVI_MEMORY_CHANGE(patch):
    """Select a GX-100 memory and use its Program Change as feedback."""
    if patch < 0 or patch > 127:
        raise ValueError("GX-100 Program Change number must be in range 0..127")

    return ClientParameterMapping.get(
        name = "BOSS GX-100 navi PC " + str(patch),
        set = ProgramChange(patch),
        response = ProgramChange(0)
    )


##############################################################################################################################################
# Stomp sync helpers (see SYNC_GX100_STOMPS). These avoid per-request allocations:
# the RQ1 message is created once and its bytes are rewritten in place.
##############################################################################################################################################

def MAPPING_RX_DT1():
    """Receive any GX-100 DT1 reply. ``address`` (packed) and ``value`` (data bytes) hold the last one."""
    name = "BOSS GX-100 DT1"
    for mapping in ClientParameterMapping._mappings:
        if mapping.name == name:
            return mapping

    mapping = _Dt1Mapping(name)
    ClientParameterMapping._mappings.append(mapping)
    return mapping


def MAPPING_RX_ACTIVE_SENSING():
    """Receive the Active Sensing (FE) the GX-100 transmits about every 250 ms."""
    name = "BOSS GX-100 active sensing"
    for mapping in ClientParameterMapping._mappings:
        if mapping.name == name:
            return mapping

    mapping = _ActiveSensingMapping(name)
    ClientParameterMapping._mappings.append(mapping)
    return mapping


def gx100_rq1_message():
    """A reusable RQ1 SysEx; set its address and size with gx100_set_rq1()."""
    message = SystemExclusive(
        manufacturer_id = [0x41],
        data = [_GX100_DEVICE_ID] + _GX100_MODEL_ID + [_GX100_RQ1] + [0] * 9
    )
    message.data = bytearray(message.data)
    return message


def gx100_set_rq1(message, address, size):
    """Rewrite a message from gx100_rq1_message() to read ``size`` bytes at ``address`` (both packed)."""
    data = message.data
    checksum = 0
    for index in range(4):
        shift = 21 - 7 * index
        data[7 + index] = (address >> shift) & 0x7F
        data[11 + index] = (size >> shift) & 0x7F
        checksum += data[7 + index] + data[11 + index]
    data[15] = (-checksum) % 0x80


def gx100_assign_address(slot):
    """Packed address of ASSIGN ``slot`` (1..20) in the temporary memory."""
    slot -= 1
    return (0x10 << 21) | ((0x02 + slot // 2) << 7) | (0x40 if slot % 2 else 0x00)


def gx100_fx_item_state_address(fx_item):
    """Packed address of the OFF/ON parameter of FX Item ``fx_item`` (1..20) in the temporary memory."""
    return (0x10 << 21) | ((0x11 + 2 * (fx_item - 1)) << 7) | 0x01


def gx100_nibbles(data, start):
    """Decode four 4-bit digits (Roland nibble format). Returns None if invalid."""
    if len(data) < start + 4:
        return None
    value = 0
    for index in range(start, start + 4):
        if data[index] > 0x0F:
            return None
        value = (value << 4) + data[index]
    return value


def gx100_assign_fx_item(data, control):
    """FX Item (1..20) switched ON/OFF by CC ``control`` through the ASSIGN slot
    read in ``data`` (offsets 00..0E), or 0 if the slot does not do that.
    """
    if len(data) < GX100_ASSIGN_READ_SIZE or data[_ASSIGN_SW] != 1:
        return 0

    if 64 <= control <= 95:
        source = control - 12
    elif 1 <= control <= 31:
        source = control + 20
    else:
        return 0

    if data[_ASSIGN_SOURCE] != source:
        return 0
    if gx100_nibbles(data, _ASSIGN_TARGET) != _TARGET_EFFECT_ON_OFF:
        return 0

    fx_item = data[_ASSIGN_TARGET_FX_ITEM]
    if fx_item >= _MAX_FX_ITEMS:
        return 0
    return fx_item + 1


class _Dt1Mapping(ClientParameterMapping):
    def __init__(self, name):
        super().__init__(
            name = name,
            create_key = ClientParameterMapping,
            response = _roland_dt1_template(_CURRENT_MEMORY_ADDRESS),
        )
        self.address = -1

    def parse(self, midi_message):
        if not isinstance(midi_message, SystemExclusive):
            return False
        manufacturer_id = midi_message.manufacturer_id
        if len(manufacturer_id) != 1 or manufacturer_id[0] != 0x41:
            return False

        data = midi_message.data
        # Header (7), address (4), at least one data byte, checksum.
        if len(data) < 13 or data[0] != _GX100_DEVICE_ID or data[6] != _GX100_DT1:
            return False
        for index in range(5):
            if data[1 + index] != _GX100_MODEL_ID[index]:
                return False

        # Roland checksum: address + data + checksum is a multiple of 128.
        checksum = 0
        for index in range(7, len(data)):
            checksum += data[index]
        if checksum % 0x80:
            return False

        self.address = (data[7] << 21) | (data[8] << 14) | (data[9] << 7) | data[10]
        self.value = data[11:-1]
        return True


class _ActiveSensingMapping(ClientParameterMapping):
    def __init__(self, name):
        # Any truthy response makes the Client keep a permanent listener.
        super().__init__(
            name = name,
            create_key = ClientParameterMapping,
            response = 0xFE,
        )

    def parse(self, midi_message):
        # Without importing adafruit_midi.active_sensing (saves RAM), FE arrives
        # as MIDIUnknownEvent(status = 0xFE); with it, as ActiveSensing.
        return getattr(midi_message, "status", None) == 0xFE or getattr(midi_message, "_STATUS", None) == 0xFE
