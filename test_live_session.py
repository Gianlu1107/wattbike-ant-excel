import asyncio
import unittest
from unittest.mock import patch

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
