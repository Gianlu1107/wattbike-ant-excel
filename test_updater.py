"""Regression tests for release selection and downloads (no installer execution)."""
import io
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wattbike_logger import updater


class UpdaterTests(unittest.TestCase):
    def test_select_only_compatible_assets(self):
        names = [
            "WattbikeLogger-windows-x64-Setup.exe",
            "WattbikeLogger-macos-arm64.pkg",
            "WattbikeLogger-macos-arm64-app.zip",
            "WattbikeLogger-linux-x64.deb",
            "wdi-simple.exe",
        ]
        assets = [{"name": name} for name in names]
        for system, arch, expected in (
            ("win32", "AMD64", assets[0]),
            ("darwin", "arm64", assets[1]),
            ("linux", "x86_64", assets[3]),
            ("darwin", "x86_64", None),
            ("linux", "aarch64", None),
            ("win32", "x86", None),
        ):
            with self.subTest(system=system, arch=arch), \
                    patch.object(updater.sys, "platform", system), \
                    patch.object(updater.platform, "machine", return_value=arch):
                self.assertEqual(updater._pick_asset(assets), expected)
                self.assertIsNone(updater._pick_asset([assets[-1]]))
                if expected:
                    incompatible = [asset for asset in assets if asset not in (expected, assets[2])]
                    self.assertIsNone(updater._pick_asset(incompatible))

    def test_reject_incomplete_download(self):
        response = io.BytesIO(b"short")
        response.headers = {"Content-Length": "10"}
        with tempfile.TemporaryDirectory() as root, \
                patch.object(updater.urllib.request, "urlopen", return_value=response):
            dest = Path(root) / "update.exe"
            with self.assertRaises(OSError):
                updater.download_file("https://example.com/update.exe", dest)
            self.assertFalse(dest.exists())

    def test_tls_failure_does_not_disable_verification(self):
        with patch.object(updater.ssl, "create_default_context", side_effect=ssl.SSLError), \
                patch.object(updater.ssl, "_create_unverified_context") as unverified:
            with self.assertRaises(ssl.SSLError):
                updater._ssl_context()
            unverified.assert_not_called()


if __name__ == "__main__":
    unittest.main()
