import sys
import unittest
from unittest.mock import patch

from .mocks_lib import *


with patch.dict(sys.modules, {
    "micropython": MockMicropython,
    "adafruit_midi": MockAdafruitMIDI(),
    "adafruit_midi.control_change": MockAdafruitMIDIControlChange(),
    "adafruit_midi.program_change": MockAdafruitMIDIProgramChange(),
    "adafruit_midi.system_exclusive": MockAdafruitMIDISystemExclusive(),
}):
    from adafruit_midi.control_change import ControlChange
    from adafruit_midi.program_change import ProgramChange
    from adafruit_midi.system_exclusive import SystemExclusive
    from lib.pyswitch.controller.client import Client, ClientParameterMapping
    from lib.pyswitch.clients.boss.gx100 import actions as gx100_actions
    from lib.pyswitch.clients.boss.gx100.actions import NAVI_PATCH_DOWN, NAVI_PATCH_UP, SHOW_RECEIVED_MEMORY, SYNC_GX100_MEMORY, SYNC_GX100_STOMPS
    from lib.pyswitch.clients.boss.gx100.mappings import (
        MAPPING_NAVI_MEMORY_CHANGE,
        MAPPING_RX_ACTIVE_SENSING,
        MAPPING_RX_DT1,
        gx100_assign_address,
        gx100_assign_fx_item,
        gx100_fx_item_state_address,
        gx100_rq1_message,
        gx100_set_rq1,
        MAPPING_RX_ASSIGN_CONTROL_CHANGE,
        MAPPING_RX_CURRENT_MEMORY,
        MAPPING_RX_FX_ITEM_STATE,
        MAPPING_RX_MEMORY_CHANGE,
        MAPPING_STOMP_CONTROL_CHANGE,
        MAPPING_TX_MEMORY_CHANGE,
    )
    from .mocks_appl import MockClientRequestListener, MockMidiController


class TestBossGx100Mappings(unittest.TestCase):

    def setUp(self):
        ClientParameterMapping._mappings = []

    def test_receive_memory_change(self):
        mapping = MAPPING_RX_MEMORY_CHANGE()

        self.assertTrue(mapping.parse(ProgramChange(42)))
        self.assertEqual(mapping.value, 42)

    def test_receive_assign_control_change(self):
        mapping = MAPPING_RX_ASSIGN_CONTROL_CHANGE(12)

        self.assertFalse(mapping.parse(ControlChange(11, 127)))
        self.assertTrue(mapping.parse(ControlChange(12, 87)))
        self.assertEqual(mapping.value, 87)

    def test_reject_invalid_control_change_number(self):
        with self.assertRaises(ValueError):
            MAPPING_RX_ASSIGN_CONTROL_CHANGE(-1)

        with self.assertRaises(ValueError):
            MAPPING_RX_ASSIGN_CONTROL_CHANGE(128)
    def test_create_memory_receive_action(self):
        action = SHOW_RECEIVED_MEMORY()
        self.assertIsNotNone(action.callback)
    def test_create_stomp_mapping(self):
        mapping = MAPPING_STOMP_CONTROL_CHANGE(64)
        self.assertEqual(mapping.set.control, 64)
        self.assertEqual(mapping.response.control, 64)

    def test_publish_stomp_feedback_updates_its_listeners_without_sending_cc(self):
        client = Client(MockMidiController(), {})
        mapping = MAPPING_STOMP_CONTROL_CHANGE(64)
        listener = MockClientRequestListener()
        client.register(mapping, listener)

        client.publish_value(mapping, 127)

        self.assertEqual(mapping.value, 127)
        self.assertEqual(listener.parameter_changed_calls, [mapping])
        self.assertEqual(client.midi.messages_sent, [])

    def test_reject_invalid_stomp_control_change_number(self):
        with self.assertRaises(ValueError):
            MAPPING_STOMP_CONTROL_CHANGE(63)

        with self.assertRaises(ValueError):
            MAPPING_STOMP_CONTROL_CHANGE(96)
    def test_create_navi_memory_mapping(self):
        mapping = MAPPING_NAVI_MEMORY_CHANGE(5)
        self.assertEqual(mapping.set.patch, 5)
        self.assertTrue(mapping.parse(ProgramChange(5)))
        self.assertEqual(mapping.value, 5)

    def test_create_memory_send_mapping(self):
        mapping = MAPPING_TX_MEMORY_CHANGE()
        mapping.set_value(42)
        self.assertEqual(mapping.set.patch, 42)

    def test_read_current_memory_with_gx100_rq1(self):
        mapping = MAPPING_RX_CURRENT_MEMORY()
        self.assertEqual(mapping.request.manufacturer_id, [0x41])
        self.assertEqual(mapping.request.data[-5:], [0x00, 0x00, 0x00, 0x04, 0x7C])

        response = SystemExclusive(
            manufacturer_id = [0x41],
            data = [0x10, 0x00, 0x00, 0x00, 0x00, 0x0B, 0x12,
                    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0x0B, 0x00]
        )
        self.assertTrue(mapping.parse(response))
        self.assertEqual(mapping.value, 43)

    def test_read_fx_item_state_with_gx100_rq1(self):
        mapping = MAPPING_RX_FX_ITEM_STATE(3)
        self.assertEqual(mapping.request.data[-5:], [0x00, 0x00, 0x00, 0x01, 0x59])

        response = SystemExclusive(
            manufacturer_id = [0x41],
            data = [0x10, 0x00, 0x00, 0x00, 0x00, 0x0B, 0x12,
                    0x10, 0x00, 0x15, 0x01, 0x01, 0x59]
        )
        self.assertTrue(mapping.parse(response))
        self.assertEqual(mapping.value, 1)

    def test_reject_invalid_fx_item(self):
        with self.assertRaises(ValueError):
            MAPPING_RX_FX_ITEM_STATE(0)

        with self.assertRaises(ValueError):
            MAPPING_RX_FX_ITEM_STATE(21)

    def test_sync_action_requests_the_current_memory(self):
        client = type("Client", (), {"requests": [], "request": lambda self, mapping, listener: self.requests.append((mapping, listener))})()
        application = type("Application", (), {"client": client})()
        callback = SYNC_GX100_MEMORY().callback
        callback._appl = application

        callback.push()
        self.assertEqual(len(client.requests), 1)
        self.assertIs(callback._mapping, client.requests[0][0])

    def test_patch_navigation_crosses_bank_boundaries(self):
        application = type("Application", (), {"client": type("Client", (), {
            "set_calls": [],
            "set": lambda self, mapping, value: self.set_calls.append((mapping, value)),
            "publish_value": lambda self, mapping, value: setattr(mapping, "value", value),
        })()})()

        patch_up = NAVI_PATCH_UP().callback
        patch_up._appl = application
        patch_up._memory.value = 3
        patch_up.push()

        patch_down = NAVI_PATCH_DOWN().callback
        patch_down._appl = application
        patch_down._memory.value = 4
        patch_down.push()

        self.assertEqual(application.client.set_calls[0][1], 4)
        self.assertEqual(application.client.set_calls[1][1], 3)

    def test_navigation_clamps_to_pc_1_through_pc_100(self):
        application = type("Application", (), {"client": type("Client", (), {
            "set_calls": [],
            "set": lambda self, mapping, value: self.set_calls.append((mapping, value)),
            "publish_value": lambda self, mapping, value: setattr(mapping, "value", value),
        })()})()
        callback = NAVI_PATCH_UP().callback
        callback._appl = application
        callback._memory.value = 99

        callback.push()
        self.assertEqual(application.client.set_calls[0][1], 99)

    def test_navigation_does_not_poll_the_current_memory(self):
        client = type("Client", (), {
            "requests": [],
            "request": lambda self, mapping, listener: self.requests.append(mapping),
        })()
        callback = NAVI_PATCH_UP().callback
        callback._Callback__appl = type("Application", (), {"client": client})()
        callback._appl = callback._Callback__appl

        callback.update()
        self.assertEqual(client.requests, [])

    def test_navigation_follows_program_changes_from_the_gx100(self):
        application = type("Application", (), {"client": type("Client", (), {
            "set_calls": [],
            "published": [],
            "set": lambda self, mapping, value: self.set_calls.append((mapping, value)),
            "publish_value": lambda self, mapping, value: self.published.append((mapping, value)),
        })()})()
        callback = NAVI_PATCH_UP().callback
        callback._appl = application
        callback._Callback__listener = None
        callback._memory.value = 3

        # Memory changed on the GX-100 panel: PC 37 (zero based 36).
        callback._pc_memory.value = 36
        callback.parameter_changed(callback._pc_memory)
        self.assertEqual(callback._memory.value, 36)

        callback.push()
        self.assertEqual(application.client.set_calls[0][1], 37)
        # The own PC is published locally (stomp sync / display without PC echo).
        self.assertEqual(application.client.published, [(callback._pc_memory, 37)])

    def test_navigation_uses_received_pc_without_rq1_value(self):
        application = type("Application", (), {"client": type("Client", (), {
            "set_calls": [],
            "set": lambda self, mapping, value: self.set_calls.append((mapping, value)),
            "publish_value": lambda self, mapping, value: setattr(mapping, "value", value),
        })()})()
        callback = NAVI_PATCH_DOWN().callback
        callback._appl = application
        callback._memory.value = None
        callback._pc_memory.value = 0

        callback.push()
        self.assertEqual(application.client.set_calls[0][1], 0)

    def test_reject_invalid_navi_program_change_number(self):
        with self.assertRaises(ValueError):
            MAPPING_NAVI_MEMORY_CHANGE(-1)

        with self.assertRaises(ValueError):
            MAPPING_NAVI_MEMORY_CHANGE(128)


##############################################################################################################################################
# Stomp sync through the per-patch ASSIGNs (SYNC_GX100_STOMPS)
##############################################################################################################################################

_ASSIGN_EMPTY = [0] * 15


def _assign(cc, fx_item, target = 1, sw = 1):
    """ASSIGN slot bytes 00..0E: SW, TARGET_FX_ITEM, TARGET (4 nibbles), MIN/MAX, SOURCE."""
    data = [0] * 15
    data[0] = sw
    data[1] = fx_item - 1
    data[2:6] = [(target >> 12) & 0xF, (target >> 8) & 0xF, (target >> 4) & 0xF, target & 0xF]
    data[14] = cc - 12 if cc >= 64 else cc + 20
    return data


def _unpack(address):
    return [(address >> 21) & 0x7F, (address >> 14) & 0x7F, (address >> 7) & 0x7F, address & 0x7F]


def _dt1(address, data):
    address = _unpack(address)
    checksum = (-(sum(address) + sum(data))) % 0x80
    return SystemExclusive(
        manufacturer_id = [0x41],
        data = [0x10, 0x00, 0x00, 0x00, 0x00, 0x0B, 0x12] + address + list(data) + [checksum]
    )


class _ActiveSensing:
    # What adafruit_midi delivers for FE when active_sensing is not imported.
    status = 0xFE


class _RecordingMidi:
    def __init__(self):
        self.sent = []

    def send(self, midi_message):
        # The RQ1 message object is reused, so keep a copy of its bytes.
        if isinstance(midi_message, SystemExclusive):
            self.sent.append(list(midi_message.data))
        else:
            self.sent.append(midi_message)

    def receive(self):
        return None


class _Application:
    def __init__(self):
        self.midi = _RecordingMidi()
        self.client = Client(self.midi, {})
        self.updateables = []

    def add_updateable(self, updateable):
        self.updateables.append(updateable)


class TestBossGx100Mappings_AssignDecoding(unittest.TestCase):

    def setUp(self):
        ClientParameterMapping._mappings = []

    def test_assign_matches_source_cc_and_effect_on_off_target(self):
        self.assertEqual(gx100_assign_fx_item(_assign(64, 3), 64), 3)
        self.assertEqual(gx100_assign_fx_item(_assign(67, 20), 67), 20)
        self.assertEqual(gx100_assign_fx_item(_assign(95, 1), 95), 1)
        # SOURCE CC#1..31 = 21..51
        self.assertEqual(gx100_assign_fx_item(_assign(1, 2), 1), 2)

    def test_assign_without_match_gives_no_fx_item(self):
        self.assertEqual(gx100_assign_fx_item(_assign(64, 3), 65), 0)            # other CC
        self.assertEqual(gx100_assign_fx_item(_assign(64, 3, sw = 0), 64), 0)    # SW OFF
        self.assertEqual(gx100_assign_fx_item(_assign(64, 3, target = 2), 64), 0)  # not EFFECT ON/OFF
        self.assertEqual(gx100_assign_fx_item(_assign(64, 3, target = 0x101), 64), 0)
        self.assertEqual(gx100_assign_fx_item(_ASSIGN_EMPTY, 64), 0)
        self.assertEqual(gx100_assign_fx_item(_assign(64, 3)[:14], 64), 0)      # short reply

        data = _assign(64, 3)
        data[1] = 20   # TARGET_FX_ITEM out of range
        self.assertEqual(gx100_assign_fx_item(data, 64), 0)

        data = _assign(64, 3)
        data[3] = 0x10   # invalid nibble
        self.assertEqual(gx100_assign_fx_item(data, 64), 0)

    def test_addresses(self):
        self.assertEqual(_unpack(gx100_assign_address(1)), [0x10, 0x00, 0x02, 0x00])
        self.assertEqual(_unpack(gx100_assign_address(2)), [0x10, 0x00, 0x02, 0x40])
        self.assertEqual(_unpack(gx100_assign_address(3)), [0x10, 0x00, 0x03, 0x00])
        self.assertEqual(_unpack(gx100_assign_address(20)), [0x10, 0x00, 0x0B, 0x40])
        self.assertEqual(_unpack(gx100_fx_item_state_address(1)), [0x10, 0x00, 0x11, 0x01])
        self.assertEqual(_unpack(gx100_fx_item_state_address(20)), [0x10, 0x00, 0x37, 0x01])

    def test_reusable_rq1_message(self):
        message = gx100_rq1_message()
        gx100_set_rq1(message, gx100_fx_item_state_address(3), 1)
        # Same bytes as the existing FX Item 3 state request.
        self.assertEqual(list(message.data), list(MAPPING_RX_FX_ITEM_STATE(3).request.data))

        gx100_set_rq1(message, gx100_assign_address(2), 0x0F)
        self.assertEqual(list(message.data), [0x10, 0x00, 0x00, 0x00, 0x00, 0x0B, 0x11,
                                              0x10, 0x00, 0x02, 0x40, 0x00, 0x00, 0x00, 0x0F, 0x1F])

        gx100_set_rq1(message, 0, 4)
        self.assertEqual(list(message.data)[-5:], [0x00, 0x00, 0x00, 0x04, 0x7C])

    def test_dt1_mapping_accepts_any_address_with_valid_checksum(self):
        mapping = MAPPING_RX_DT1()
        self.assertTrue(mapping.parse(_dt1(gx100_assign_address(5), _assign(66, 7))))
        self.assertEqual(mapping.address, gx100_assign_address(5))
        self.assertEqual(list(mapping.value), _assign(66, 7))

        bad = _dt1(gx100_assign_address(5), _assign(66, 7))
        bad.data[-1] = (bad.data[-1] + 1) % 0x80
        self.assertFalse(mapping.parse(bad))
        self.assertFalse(mapping.parse(ProgramChange(1)))
        self.assertFalse(mapping.parse(SystemExclusive(manufacturer_id = [0x00, 0x20, 0x33], data = [0] * 20)))

        rq1 = gx100_rq1_message()
        gx100_set_rq1(rq1, 0, 4)
        self.assertFalse(mapping.parse(rq1))   # RQ1 is not a DT1

    def test_active_sensing_mapping(self):
        mapping = MAPPING_RX_ACTIVE_SENSING()
        self.assertTrue(mapping.parse(_ActiveSensing()))
        self.assertTrue(mapping.parse(type("ActiveSensing", (), {"_STATUS": 0xFE})()))
        self.assertFalse(mapping.parse(type("Clock", (), {"status": 0xF8})()))
        self.assertFalse(mapping.parse(ProgramChange(0xFE & 0x7F)))
        self.assertFalse(mapping.parse(ControlChange(64, 127)))


class TestBossGx100StompSync(unittest.TestCase):

    def setUp(self):
        ClientParameterMapping._mappings = []
        self.now = 0
        clock = patch.object(gx100_actions, "get_current_millis", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

        self.appl = _Application()
        self.client = self.appl.client
        self.listeners = {}
        for control in [64, 65, 66, 67]:
            listener = MockClientRequestListener()
            self.client.register(MAPPING_STOMP_CONTROL_CHANGE(control), listener)
            self.listeners[control] = listener

        self.callback = SYNC_GX100_STOMPS([64, 65, 66, 67]).callback
        self.callback.init(self.appl)

    # Helpers

    def _sent(self):
        sent = self.appl.midi.sent
        self.appl.midi.sent = []
        return sent

    def _rq1(self, address, size):
        message = gx100_rq1_message()
        gx100_set_rq1(message, address, size)
        return list(message.data)

    def _answer(self, address, data):
        self.client.receive(_dt1(address, data))

    def _answer_memory(self, memory):
        self._answer(0, [(memory >> 12) & 0xF, (memory >> 8) & 0xF, (memory >> 4) & 0xF, memory & 0xF])

    def _stomp(self, control):
        return MAPPING_STOMP_CONTROL_CHANGE(control).value

    def _run_scan(self, slots, fx_states):
        """Answer every request of a running scan. slots: {slot: data}, fx_states: {item: 0/1}."""
        while True:
            sent = self._sent()
            if not sent:
                return
            self.assertEqual(len(sent), 1)   # one request in flight at a time
            address = (sent[0][7] << 21) | (sent[0][8] << 14) | (sent[0][9] << 7) | sent[0][10]
            for slot in range(1, 21):
                if address == gx100_assign_address(slot):
                    self.assertEqual(sent[0][11:15], [0, 0, 0, 0x0F])
                    self._answer(address, slots.get(slot, _ASSIGN_EMPTY))
                    break
            else:
                for item in range(1, 21):
                    if address == gx100_fx_item_state_address(item):
                        self._answer(address, [fx_states[item]])
                        break
                else:
                    self.fail("unexpected request " + repr(sent[0]))

    # Startup

    def test_startup_requests_the_current_memory_then_syncs(self):
        self.callback.update()
        self.assertEqual(self._sent(), [self._rq1(0, 4)])

        self._answer_memory(5)
        # NAVI / display follow the memory as if a PC was received.
        self.assertEqual(MAPPING_RX_CURRENT_MEMORY().value, 5)
        self.assertEqual(MAPPING_RX_MEMORY_CHANGE().value, 5)
        self.assertEqual(self.appl.midi.sent, [self._rq1(gx100_assign_address(1), 0x0F)])

        self._run_scan({1: _assign(64, 3), 2: _assign(65, 5), 3: _assign(66, 7)}, {3: 1, 5: 0, 7: 1})
        self.assertEqual([self._stomp(c) for c in [64, 65, 66, 67]], [127, 0, 127, 0])

    def test_startup_retries_every_3_seconds_without_flooding(self):
        self.callback.update()
        self.assertEqual(len(self._sent()), 1)

        for self.now in range(200, 3000, 200):
            self.callback.update()
        self.assertEqual(self._sent(), [])

        self.now = 3000
        self.callback.update()
        self.assertEqual(self._sent(), [self._rq1(0, 4)])

        for self.now in range(3200, 6000, 200):
            self.callback.update()
        self.assertEqual(self._sent(), [])

        self.now = 6000
        self.callback.update()
        self.assertEqual(self._sent(), [self._rq1(0, 4)])

    def test_memory_above_pc_range_syncs_without_publishing_a_pc(self):
        self.callback.update()
        self._sent()
        self._answer_memory(150)
        self.assertEqual(MAPPING_RX_CURRENT_MEMORY().value, 150)
        self.assertIsNone(MAPPING_RX_MEMORY_CHANGE().value)
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(1), 0x0F)])

    # Scan

    def test_patch_change_syncs_through_the_assigns(self):
        self.client.publish_value(MAPPING_RX_MEMORY_CHANGE(), 1)
        self._run_scan({
            1: _assign(65, 6, sw = 0),         # SW OFF: ignored
            2: _assign(64, 1, target = 2),     # CC 64 on a parameter, not ON/OFF
            5: _assign(67, 4),
            9: _assign(64, 1),                 # first ON/OFF ASSIGN for CC 64
            10: _assign(64, 9),                # later slot for CC 64: ignored
            12: _assign(66, 2),
        }, {1: 0, 2: 1, 4: 1})
        self.assertEqual([self._stomp(c) for c in [64, 65, 66, 67]], [0, 0, 127, 127])

        # Each stomp gets None then the value so the Stomp action re-evaluates.
        for control in [64, 65, 66, 67]:
            self.assertGreaterEqual(len(self.listeners[control].parameter_changed_calls), 2)

    def test_unassigned_ccs_are_switched_off(self):
        for control in [64, 65, 66, 67]:
            self.client.publish_value(MAPPING_STOMP_CONTROL_CHANGE(control), 127)

        self.client.publish_value(MAPPING_RX_MEMORY_CHANGE(), 3)
        self._run_scan({4: _assign(66, 2, target = 7)}, {})
        self.assertEqual([self._stomp(c) for c in [64, 65, 66, 67]], [0, 0, 0, 0])

    def test_scan_stops_once_every_cc_is_found(self):
        self.client.publish_value(MAPPING_RX_MEMORY_CHANGE(), 0)
        for slot, data in [(1, _assign(67, 1)), (2, _assign(66, 2)), (3, _assign(65, 3))]:
            self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(slot), 0x0F)])
            self._answer(gx100_assign_address(slot), data)
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(4), 0x0F)])
        self._answer(gx100_assign_address(4), _assign(64, 4))

        # No slot 5: the FX states follow directly.
        self.assertEqual(self._sent(), [self._rq1(gx100_fx_item_state_address(4), 1)])

    def test_ccs_on_the_same_fx_item_read_it_once(self):
        self.client.publish_value(MAPPING_RX_MEMORY_CHANGE(), 0)
        self._run_scan({1: _assign(64, 2), 2: _assign(65, 2)}, {2: 1})
        self.assertEqual([self._stomp(c) for c in [64, 65, 66, 67]], [127, 127, 0, 0])

    def test_sync_sends_only_rq1(self):
        sent = []
        self.appl.midi.send = lambda message: (sent.append(message), _RecordingMidi.send(self.appl.midi, message))
        self.client.publish_value(MAPPING_RX_MEMORY_CHANGE(), 0)
        self._run_scan({1: _assign(64, 2)}, {2: 1})

        self.assertEqual(self._stomp(64), 127)
        self.assertEqual(len(sent), 21)   # 20 ASSIGN slots + 1 FX Item
        for message in sent:
            self.assertIsInstance(message, SystemExclusive)
            self.assertEqual(message.data[6], 0x11)

    def test_new_patch_change_supersedes_a_running_sync(self):
        memory = MAPPING_RX_MEMORY_CHANGE()
        self.client.publish_value(memory, 0)
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(1), 0x0F)])

        # Rapid change: the slot 1 request of memory 0 is still in flight.
        self.client.publish_value(memory, 1)
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(1), 0x0F)])

        # Stale reply (memory 0) is dropped, nothing new requested.
        self._answer(gx100_assign_address(1), _assign(64, 3))
        self.assertEqual(self._sent(), [])

        # Reply for memory 1 is used.
        self._answer(gx100_assign_address(1), _assign(64, 5))
        self.assertEqual(self.appl.midi.sent, [self._rq1(gx100_assign_address(2), 0x0F)])
        self._run_scan({}, {5: 0})
        self.assertEqual(self._stomp(64), 0)
        self.assertEqual(self.callback._items, [0, 0, 0, 0])

    def test_three_changes_within_one_round_trip(self):
        memory = MAPPING_RX_MEMORY_CHANGE()
        slot_1 = gx100_assign_address(1)
        for memory_number in [0, 1, 2]:
            self.client.publish_value(memory, memory_number)
        self.assertEqual(self._sent(), [self._rq1(slot_1, 0x0F)] * 3)

        # Replies come in order: memory 0, memory 1 (both stale), memory 2.
        self._answer(slot_1, _assign(64, 3))
        self._answer(slot_1, _assign(64, 4))
        self.assertEqual(self._sent(), [])
        self._answer(slot_1, _assign(64, 5))
        self.assertEqual(self.appl.midi.sent, [self._rq1(gx100_assign_address(2), 0x0F)])
        self._run_scan({}, {5: 1})
        self.assertEqual(self._stomp(64), 127)

    def test_foreign_dt1_does_not_consume_a_stale_marker(self):
        memory = MAPPING_RX_MEMORY_CHANGE()
        slot_1 = gx100_assign_address(1)
        self.client.publish_value(memory, 0)
        self.client.publish_value(memory, 1)
        self._sent()

        self._answer_memory(1)                  # NAVI's own RQ1 current memory reply
        self._answer(slot_1, _assign(64, 3))    # stale (memory 0)
        self.assertEqual(self._sent(), [])
        self._answer(slot_1, _assign(64, 5))
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(2), 0x0F)])

    def test_superseded_reply_with_other_address_is_ignored(self):
        memory = MAPPING_RX_MEMORY_CHANGE()
        self.client.publish_value(memory, 0)
        self._sent()
        self._answer(gx100_assign_address(1), _ASSIGN_EMPTY)
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(2), 0x0F)])

        self.client.publish_value(memory, 1)
        self._answer(gx100_assign_address(2), _assign(64, 3))   # late reply of the old sync
        self.assertEqual(self.appl.midi.sent, [self._rq1(gx100_assign_address(1), 0x0F)])
        self._run_scan({1: _assign(64, 8)}, {8: 1})
        self.assertEqual(self._stomp(64), 127)

    def test_pc_echo_of_navi_selection_does_not_restart_the_sync(self):
        memory = MAPPING_RX_MEMORY_CHANGE()
        self.client.publish_value(memory, 4)   # NAVI publishes its own PC
        self._sent()
        self.client.receive(ProgramChange(4))  # GX-100 echo
        self.assertEqual(self._sent(), [])

        self.client.receive(ProgramChange(5))  # a different memory restarts
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(1), 0x0F)])

    def test_lost_reply_is_resent_then_given_up_without_polling(self):
        self.client.publish_value(MAPPING_RX_MEMORY_CHANGE(), 0)
        request = self._rq1(gx100_assign_address(1), 0x0F)
        self.assertEqual(self._sent(), [request])

        self.now = 400
        self.callback.update()
        self.assertEqual(self._sent(), [])
        self.now = 600
        self.callback.update()
        self.assertEqual(self._sent(), [request])
        self.now = 1200
        self.callback.update()
        self.assertEqual(self._sent(), [request])
        self.now = 1800
        self.callback.update()
        self.assertEqual(self._sent(), [])

        for self.now in range(2000, 20000, 200):
            self.callback.update()
        self.assertEqual(self._sent(), [])

    def test_no_polling_once_synced(self):
        self.callback.update()
        self._sent()
        self._answer_memory(0)
        self._run_scan({1: _assign(64, 1), 2: _assign(65, 2), 3: _assign(66, 3), 4: _assign(67, 4)},
                       {1: 1, 2: 0, 3: 1, 4: 0})
        for self.now in range(0, 20000, 200):
            self.callback.update()
            if self.now % 250 == 0:
                self.client.receive(_ActiveSensing())
        self.assertEqual(self._sent(), [])

    # Active Sensing

    def test_first_active_sensing_does_not_repeat_the_startup_sync(self):
        self.callback.update()
        self._sent()
        self.now = 100
        self.client.receive(_ActiveSensing())
        self.assertEqual(self._sent(), [])

    def test_first_active_sensing_while_waiting_for_the_retry_syncs_at_once(self):
        # Mini6 first: the startup request was not answered.
        self.callback.update()
        self._sent()
        self.now = 1000
        self.callback.update()

        # GX-100 switched on.
        self.now = 1500
        self.client.receive(_ActiveSensing())
        self.assertEqual(self._sent(), [self._rq1(0, 4)])
        self._answer_memory(2)
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(1), 0x0F)])

    def test_active_sensing_after_a_gap_resyncs(self):
        self.callback.update()
        self._sent()
        self._answer_memory(0)
        self._run_scan({}, {})

        for self.now in range(250, 5000, 250):
            self.client.receive(_ActiveSensing())
        self.assertEqual(self._sent(), [])

        # GX-100 power cycled: no FE for 3 s, then FE again.
        self.now = 8000
        self.client.receive(_ActiveSensing())
        self.assertEqual(self._sent(), [self._rq1(0, 4)])
        self._answer_memory(7)
        self.assertEqual(MAPPING_RX_MEMORY_CHANGE().value, 7)
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(1), 0x0F)])

    def test_no_polling_while_the_gx100_is_off(self):
        self.callback.update()
        self._sent()
        self.now = 100
        self.client.receive(_ActiveSensing())   # seen once ...

        # ... then the GX-100 goes off before answering: no requests while silent.
        for self.now in range(200, 30000, 200):
            self.callback.update()
        self.assertEqual(self._sent(), [])

        self.now = 30100
        self.client.receive(_ActiveSensing())
        self.assertEqual(self._sent(), [self._rq1(0, 4)])

    def test_pc_during_startup_supersedes_the_memory_request(self):
        self.callback.update()
        self._sent()
        self.client.receive(ProgramChange(9))
        self.assertEqual(self._sent(), [self._rq1(gx100_assign_address(1), 0x0F)])

        # The late memory reply is dropped.
        self._answer_memory(3)
        self.assertEqual(self._sent(), [])
        self.assertEqual(MAPPING_RX_MEMORY_CHANGE().value, 9)

    def test_stomp_sync_has_no_display(self):
        self.callback.update_displays()
        self.callback.push()
        self.callback.release()
