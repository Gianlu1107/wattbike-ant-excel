import asyncio
import unittest
from unittest.mock import Mock, patch

from wattbike_logger.ble_wattbike import BleWattbikeSession
from wattbike_logger.live_session import LiveSession


class FakeClient:
    is_connected = True

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        self.is_connected = False

    async def start_notify(self, uuid, callback):
        pass

    async def stop_notify(self, uuid):
        pass


class BrokenClient(FakeClient):
    async def start_notify(self, uuid, callback):
        raise RuntimeError('missing CPS')


class LiveTests(unittest.TestCase):
    def test_ble_subscribe_failure(self):
        with patch('bleak.BleakClient', BrokenClient):
            session = BleWattbikeSession(address='fake')
            with self.assertRaisesRegex(RuntimeError, 'missing CPS'):
                session.start()
            self.assertFalse(session.connected)
            self.assertIsNone(session._thread)

    def test_ble_restart(self):
        with patch('bleak.BleakClient', FakeClient):
            session = BleWattbikeSession(address='fake')
            for _ in range(2):
                session.start()
                self.assertTrue(session.connected)
                session.begin_capture(123.0)
                self.assertEqual(session._started_at, 123.0)
                session.stop()
                self.assertFalse(session.connected)
                self.assertIsNone(session._thread)
            session.stop()

    def test_signal_before_go_is_not_recorded(self):
        session = LiveSession()
        session._ready = True
        session._worker = Mock()
        row = dict(source='ble', page='ble_cps', elapsed_s=0.1, instantaneous_power_w=1200)
        self.assertEqual(session.signal_age, float('inf'))
        session._emit_row(row)
        self.assertLess(session.signal_age, 1)
        self.assertEqual(session.snapshot_rows(), [])

        old_origin = session._started_at
        session.begin_capture()
        session._emit_row(row, origin=old_origin)
        self.assertEqual(session.snapshot_rows(), [])
        session._emit_row(row, origin=session._started_at)
        self.assertEqual(session.snapshot_rows(), [row])

    def test_single_zero_count_starts_capture_without_extra_delay(self):
        from wattbike_logger.gui import WattbikeApp

        app = Mock()
        app._session.signal_age = 0.1
        WattbikeApp._tick_countdown(app, 0)
        app._begin_recording.assert_called_once_with()
        app.after.assert_not_called()

    def test_open_radio_without_samples_does_not_start_countdown(self):
        from wattbike_logger.gui import WattbikeApp

        app = Mock()
        app._session.signal_age = float('inf')
        app._signal_deadline = float('inf')
        WattbikeApp._wait_for_signal(app)
        app.after.assert_called_once_with(150, app._wait_for_signal)
        app._tick_countdown.assert_not_called()
        app._session.begin_capture.assert_not_called()

    def test_multi_waits_for_coach_go(self):
        from wattbike_logger.gui import WattbikeApp

        app = Mock()
        app._session.signal_age = 0.1
        app._signal_deadline = float('inf')
        app.var_test_mode.get.return_value = 'multi'
        WattbikeApp._wait_for_signal(app)
        self.assertTrue(app._armed)
        app._session.begin_capture.assert_not_called()
        app._tick_countdown.assert_not_called()
        WattbikeApp._begin_recording(app)
        app._session.begin_capture.assert_called_once_with()
        self.assertTrue(app._recording)
        self.assertFalse(app._armed)

    def test_live_dedup_different_devices(self):
        session = LiveSession()
        session.capturing = True
        row = dict(source='ble', page='ble_cps', elapsed_s=1.0, instantaneous_power_w=0, device_id=1)
        session._emit_row(row)
        session._emit_row(dict(row, device_id=2, elapsed_s=1.1))
        self.assertEqual(len(session.rows), 2)
        session.stop()
        session._emit_row(dict(row, elapsed_s=2))
        self.assertEqual(len(session.rows), 2)


if __name__ == '__main__':
    unittest.main()
