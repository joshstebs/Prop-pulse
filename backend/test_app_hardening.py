import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import db

# Point storage at a throwaway file even if db was imported earlier in the run,
# so importing app (which initialises the database) never touches data/proppulse.db.
_TMP = tempfile.TemporaryDirectory()
db.DEFAULT_DB_PATH = Path(_TMP.name) / "test.db"

try:
    from fastapi.testclient import TestClient
except ImportError:  # httpx is only needed for these HTTP-level checks
    TestClient = None

if TestClient is not None:
    import app as app_module


@unittest.skipIf(TestClient is None, "fastapi TestClient needs httpx")
class AppHardeningTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app_module.app)

    def test_unlock_rejects_non_ascii_passcode_without_crashing(self):
        with patch.dict(os.environ, {"PROPPULSE_PASSCODE": "1234"}):
            response = self.client.post("/api/auth/unlock", json={"passcode": "pässcode"})
            self.assertEqual(response.status_code, 401)
            ok = self.client.post("/api/auth/unlock", json={"passcode": " 1234 "})
            self.assertEqual(ok.status_code, 200)
            self.assertTrue(ok.json()["token"])

    def test_live_odds_rejects_sport_keys_that_would_change_the_provider_url(self):
        with patch("live_feeds.fetch_optional_odds_api") as fetch:
            response = self.client.get("/api/odds/live", params={"sport": "../../v4/sports?x="})
            self.assertEqual(response.status_code, 422)
            fetch.assert_not_called()

    def test_live_odds_provider_failure_is_a_502(self):
        with patch("live_feeds.fetch_optional_odds_api", side_effect=OSError("HTTP Error 401")):
            response = self.client.get("/api/odds/live", params={"sport": "basketball_nba"})
            self.assertEqual(response.status_code, 502)

    def test_slip_image_upload_is_size_limited(self):
        with patch.object(app_module, "MAX_SLIP_IMAGE_BYTES", 16), \
             patch("slip_scanner.scan_slip_image_bytes") as scan:
            response = self.client.post("/api/scan-slip/image",
                                        files={"file": ("slip.png", b"x" * 17, "image/png")})
            self.assertEqual(response.status_code, 413)
            scan.assert_not_called()


if __name__ == "__main__":
    unittest.main()
