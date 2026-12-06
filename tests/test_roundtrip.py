"""Regression checks for flexible-return fares. No network or Telegram calls."""
import base64
import json
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import notify
import scan
import watch
from alert_display import business_alerts

with patch.dict(sys.modules, {"playwright.sync_api": MagicMock()}):
    import scan_js


class RoundTripWatch(unittest.TestCase):
    def setUp(self):
        clock = patch.object(watch, "datetime")
        self.addCleanup(clock.stop)
        self.clock = clock.start()
        self.clock.now.return_value = datetime(2026, 12, 6)

    def test_departure_window_and_flexible_returns(self):
        self.assertEqual(set(watch.DEPARTURES), {
            date(2027, 2, 1) + timedelta(days=n) for n in range(273)})
        self.clock.now.return_value = datetime(2027, 10, 31)
        window = watch.search_window()
        # On the last outbound date, every bookable stay, including a return
        # next year, must be reachable on each route. Resume across runs.
        with patch.object(watch, "DEPARTURES", (watch.END,)):
            first, cursor = watch.sweep_targets(watch.GOOGLE_ROUTES, 0, 37, window)
            rest, cursor = watch.sweep_targets(watch.GOOGLE_ROUTES, cursor, 695, window)
        expected = {(o, d, watch.END.isoformat(), (watch.END + timedelta(days=i)).isoformat())
                    for o, d in watch.GOOGLE_ROUTES for i in range(366)}
        self.assertEqual(len(first + rest), len(expected))
        self.assertEqual(set(first + rest), expected)
        self.assertEqual(cursor, 0)
        self.clock.now.return_value = datetime(2027, 11, 1)
        self.assertEqual(scan.build_targets(11), ([], 11))

    def test_google_sweep_and_trip_budget(self):
        targets, cursor = scan.build_targets(0)
        second, _ = scan.build_targets(cursor)
        self.assertTrue(set(targets).isdisjoint(set(second) - set(scan.WATCHLIST)))
        self.assertEqual({t[:2] for t in targets}, {("PEK", "YYZ"), ("PVG", "YYZ")})
        self.assertTrue(all(watch.valid_dates(dep, ret, watch.search_window())
                            for _, _, dep, ret in targets + second))
        with patch.object(scan_js, "PER_RUN", 4), patch.object(scan_js, "google_leads", return_value=[]):
            leads, _ = scan_js.build_targets(0)
        with patch.object(scan_js, "PER_RUN", 4), patch.object(scan_js, "google_leads", return_value=leads[:2]):
            batch, _ = scan_js.build_targets(0)
        self.assertEqual(len(batch), 4)
        self.assertEqual(len(set(batch)), 4)
        self.assertEqual({t[:2] for t in batch}, {("bjs", "yto"), ("sha", "yto")})

    def test_provider_parameters(self):
        dep, ret = "2027-10-31", "2027-11-12"

        def leg(day, origin, dest):
            data = (b'\x12\x0a' + day.encode() + b'\x28\x00\x6a\x07\x08\x01\x12\x03'
                    + origin.encode() + b'\x72\x07\x08\x01\x12\x03' + dest.encode())
            return b'\x1a' + bytes([len(data)]) + data

        for city, airport in (("sha", "PVG"), ("bjs", "PEK")):
            trip = parse_qs(urlsplit(scan_js.url(city, "yto", dep, ret)).query)
            self.assertEqual(trip, {
                "dcity": [city], "acity": ["yto"], "ddate": [dep], "rdate": [ret],
                "triptype": ["rt"], "class": ["c"], "quantity": ["1"], "nonstoponly": ["on"],
                "locale": ["en-CA"], "curr": ["CAD"],
            })
            google = parse_qs(urlsplit(scan.flight_url(dep, ret, airport, "YYZ")).query)
            payload = base64.urlsafe_b64decode(google["tfs"][0] + "===")
            self.assertEqual(google["curr"], ["CAD"])
            self.assertEqual(payload, b'\x08\x1c\x10\x02' + leg(dep, airport, "YYZ")
                             + leg(ret, "YYZ", airport) + b'\x40\x01\x48\x03\x70\x01\x98\x01\x01')

    def test_alerts_require_round_trip_and_strict_total(self):
        dep, ret = "2027-10-31", "2027-11-12"
        sample = watch.make_alert("bjs", "yto", dep, ret, 2999.99, None,
                                  scan_js.url("bjs", "yto", dep, ret))
        invalid = [dict(sample, price=p) for p in (3000, 3000.01, 0)]
        invalid += [dict(sample, dep=d) for d in ("2027-01-31", "2027-11-01")]
        invalid += [dict(sample, ret=d) for d in ("2027-10-30", "bad", None)]
        invalid += [dict(sample, origin="yto", dest="bjs"), dict(sample, cabin="premium"),
                    dict(sample, trip_type="oneway")]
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
            for part in ("北京→多伦多→北京", dep, ret, "往返直飞", "CA$2,999.99", "在 Trip.com 打开"):
                self.assertIn(part, msg)
            self.assertNotIn("单程", msg)

    def test_leads_and_history_use_both_dates(self):
        dep, ret = "2027-10-31", "2027-11-12"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "history.json"
            path.write_text(json.dumps({"prices": {
                "oneway|business|PEK-YYZ|2027-10-31": 1500,
                "business|PEKYYZ|2027-10-31|2027-11-30": 2500,
                watch.price_key("PVG", "YYZ", dep, ret): 2999,
                watch.price_key("PVG", "YYZ", dep, "2027-11-13"): 3200,
                watch.price_key("YYZ", "PVG", dep, ret): 1200,
            }}))
            with patch.object(scan_js, "GOOGLE_STATE", path):
                self.assertEqual(scan_js.google_leads(5, watch.search_window()),
                                 [("sha", "yto", dep, ret), ("sha", "yto", dep, "2027-11-13")])


if __name__ == "__main__":
    unittest.main()
