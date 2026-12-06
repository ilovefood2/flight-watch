"""Regression checks for the deployed one-way watch. No network or Telegram calls."""
import base64
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import notify
import scan
import watch
from alert_display import business_alerts

# The Trip.com scanner drives Playwright only when an actual scan is run.
with patch.dict(sys.modules, {"playwright.sync_api": MagicMock()}):
    import scan_js


class OneWayWatch(unittest.TestCase):
    def setUp(self):
        clock = self.enter_patch(patch.object(watch, "datetime"))
        clock.now.return_value = datetime(2026, 12, 6)
        self.clock = clock

    def enter_patch(self, patcher):
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_dates_and_routes(self):
        dates = watch.departure_dates()
        self.assertEqual((len(dates), dates[0], dates[-1]), (273, "2027-02-01", "2027-10-31"))
        with patch.object(scan, "SLICES", 1):
            self.assertEqual(set(scan.build_targets()), {
                (origin, "YYZ", dep) for origin in ("PEK", "PVG") for dep in dates})
        with patch.object(scan_js, "PER_RUN", 600), patch.object(scan_js, "google_leads", return_value=[]):
            targets, _ = scan_js.build_targets(0)
        self.assertEqual(set(targets), {(city, "yto", dep) for city in ("sha", "bjs") for dep in dates})
        self.clock.now.return_value = datetime(2027, 10, 31)
        self.assertEqual(watch.departure_dates(), ["2027-10-31"])
        self.clock.now.return_value = datetime(2027, 11, 1)
        self.assertEqual(watch.departure_dates(), [])

    def test_provider_parameters(self):
        for city, airport in (("sha", "PVG"), ("bjs", "PEK")):
            trip = parse_qs(urlsplit(scan_js.url(city, "yto", "2027-02-01")).query)
            self.assertEqual(trip, {
                "dcity": [city], "acity": ["yto"], "ddate": ["2027-02-01"], "triptype": ["ow"],
                "class": ["c"], "quantity": ["1"], "nonstoponly": ["on"],
                "locale": ["en-CA"], "curr": ["CAD"],
            })
            google = parse_qs(urlsplit(scan.flight_url("2027-02-01", airport, "YYZ")).query)
            payload = base64.urlsafe_b64decode(google["tfs"][0] + "===")
            self.assertEqual(google["curr"], ["CAD"])
            # One flight leg with max_stops=0. Trailer sets adult=1, cabin=3, trip=2.
            leg = (b'\x12\x0a2027-02-01\x28\x00\x6a\x07\x08\x01\x12\x03' + airport.encode()
                   + b'\x72\x07\x08\x01\x12\x03YYZ')
            self.assertEqual(payload, b'\x08\x1c\x10\x02\x1a' + bytes([len(leg)]) + leg
                             + b'\x40\x01\x48\x03\x70\x01\x98\x01\x02')

    def test_threshold_and_old_alerts(self):
        sample = watch.make_alert("bjs", "yto", "2027-02-01", 2999.99, None,
                                  scan_js.url("bjs", "yto", "2027-02-01"))
        invalid = [dict(sample, price=p) for p in (3000, 3000.01, 0)]
        invalid += [dict(sample, dep=d) for d in ("2027-01-31", "2027-11-01")]
        invalid += [dict(sample, origin="yto", dest="bjs"), dict(sample, cabin="premium"),
                    {"cabin": "business", "dep": "2027-02-01", "ret": "2027-02-14", "price": 2400}]
        self.assertEqual(business_alerts({"alerts": invalid + [sample]}), [sample])
        with tempfile.TemporaryDirectory() as tmp, patch.object(notify, "send", return_value=True) as send:
            path = Path(tmp) / "alerts.json"
            with patch.object(notify, "ALERTS_PATH", path):
                path.write_text(json.dumps({"alerts": invalid}))
                notify.main()
                send.assert_not_called()
                path.write_text(json.dumps({"alerts": invalid + [sample]}))
                notify.main()
            msg = send.call_args.args[0]
            for part in ("北京→多伦多", "单程直飞", "CA$2,999.99", "在 Trip.com 打开"):
                self.assertIn(part, msg)
            self.assertNotIn("往返", msg)

    def test_round_trip_history_does_not_supply_leads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            path.write_text(json.dumps({"prices": {
                "business|PEKYYZ|2027-02-01|2027-02-14": 1000,
                watch.price_key("PVG", "YYZ", "2027-02-01"): 2999,
            }}))
            targets = [("bjs", "yto", "2027-02-01"), ("sha", "yto", "2027-02-01")]
            with patch.object(scan_js, "GOOGLE_STATE", path):
                self.assertEqual(scan_js.google_leads(5, targets), targets[1:])


if __name__ == "__main__":
    unittest.main()
