#!/usr/bin/env python3
"""Scan Google Flights for nonstop round-trip business fares from China to Toronto."""
import base64
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

from watch import (DEPARTURES, GOOGLE_ROUTES, make_alert, matching_price, price_key,
                   search_window, sweep_targets, valid_dates)

STATE_PATH = os.environ.get("STATE_PATH", "state/prices.json")
ALERTS_PATH = os.environ.get("ALERTS_PATH", "alerts.json")
SLICES = max(1, int(os.environ.get("SLICES", 24)))

# Reference searches used to detect pages that return no fares.
WATCHLIST = [("PVG", "YYZ", "2027-02-10", "2027-02-24"), ("PVG", "YYZ", "2027-05-12", "2027-05-26")]

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
PRICE_RE = re.compile(r'aria-label="(\d+(?:,\d{3})*(?:\.\d{2})?) Canadian dollars"')
MU_UNPRICED = "unavailable. Nonstop flight with China Eastern"


def _vi(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _ld(f, p):
    return _vi(f << 3 | 2) + _vi(len(p)) + p


def _vf(f, v):
    return _vi(f << 3) + _vi(v)


def _ap(f, code):
    return _ld(f, _vf(1, 1) + _ld(2, code.encode()))


def _leg(d, a, b):
    return _ld(3, _ld(2, d.encode()) + _vf(5, 0) + _ap(13, a) + _ap(14, b))


def flight_url(dep, ret, origin, dest):
    """Round trip with nonstop legs in both directions, one adult in business."""
    body = (_vf(1, 28) + _vf(2, 2) + _leg(dep, origin, dest) + _leg(ret, dest, origin)
            + _vf(8, 1) + _vf(9, 3) + _vf(14, 1) + _vf(19, 1))
    tfs = base64.urlsafe_b64encode(body).decode().rstrip("=")
    return f"https://www.google.com/travel/flights/search?tfs={tfs}&hl=en&curr=CAD"


def cheapest(url, retries=3):
    """Return (lowest price or None, fetch_failed, china_eastern_unpriced)."""
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
            with urllib.request.urlopen(req, timeout=45) as resp:
                html = resp.read().decode("utf-8", "ignore")
            hits = [float(x.replace(",", "")) for x in PRICE_RE.findall(html)]
            # Google server-renders "Total price is unavailable" for China
            # Eastern and fills the number in client-side, so a server-side
            # scrape never sees MU's fare. Flag it rather than silently
            # presenting Air Canada's price as the cheapest nonstop.
            return (min(hits) if hits else None), False, (MU_UNPRICED in html)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if attempt == retries - 1:
                print(f"  ! fetch failed: {exc}", file=sys.stderr)
                return None, True, False
            time.sleep(4 * (attempt + 1))
    return None, True, False


def build_targets(cursor):
    window = search_window()
    refs = [t for t in WATCHLIST if valid_dates(t[2], t[3], window)]
    budget = ((len(DEPARTURES) + SLICES - 1) // SLICES) * len(GOOGLE_ROUTES)
    targets, next_cursor = sweep_targets(GOOGLE_ROUTES, cursor, budget, window, refs)
    return refs + targets, next_cursor


def main():
    state = {}
    if os.path.exists(STATE_PATH):
        try:
            state = json.load(open(STATE_PATH))
        except (json.JSONDecodeError, OSError):
            state = {}
    old = state.get("prices", {})
    new = dict(old)
    alerts = []
    attempts = failures = priced = 0
    canary_total = canary_priced = 0
    watch = set(WATCHLIST)

    targets, next_cursor = build_targets(state.get("roundtrip_cursor", 0))
    for origin, dest, dep, ret in targets:
        is_canary = (origin, dest, dep, ret) in watch
        attempts += 1
        canary_total += is_canary
        url = flight_url(dep, ret, origin, dest)
        price, failed, mu_unpriced = cheapest(url)
        failures += failed
        if price is None:
            continue
        priced += 1
        canary_priced += is_canary
        key = price_key(origin, dest, dep, ret)
        new[key] = price
        if matching_price(price):
            alerts.append(make_alert(origin, dest, dep, ret, price, old.get(key), url, mu_unpriced))
        print(f"  business {origin}->{dest} {dep} / {ret}  CA${price:,}")
        time.sleep(random.uniform(1.0, 2.2))

    # Two ways to be blocked, and the second is the sneaky one:
    #   1. hard failures - the fetch itself threw.
    #   2. soft blocking - HTTP 200 with a page carrying no prices at all,
    #      which is indistinguishable from "no nonstop on this date" unless
    #      you know the date *should* have flights. That's the canary.
    hard_blocked = attempts > 0 and failures / attempts > 0.8
    # A valid Beijing quote can arrive even when all Shanghai canaries are empty.
    soft_blocked = canary_total > 0 and priced == 0
    blocked = hard_blocked or soft_blocked

    alerts.sort(key=lambda a: a["price"])
    os.makedirs(os.path.dirname(STATE_PATH) or ".", exist_ok=True)
    json.dump({"updated": datetime.now().astimezone().isoformat(timespec="seconds"),
               "roundtrip_cursor": next_cursor, "prices": new},
              open(STATE_PATH, "w"), indent=1, sort_keys=True)
    json.dump({"alerts": alerts, "blocked": blocked, "hard_blocked": hard_blocked,
               "soft_blocked": soft_blocked, "attempts": attempts,
               "failures": failures, "canary": f"{canary_priced}/{canary_total}"},
              open(ALERTS_PATH, "w"), indent=1, ensure_ascii=False)

    print(f"\nattempts={attempts} failures={failures} "
          f"canary={canary_priced}/{canary_total} alerts={len(alerts)} "
          f"blocked={blocked}" + (" (soft)" if soft_blocked and not hard_blocked else ""))


if __name__ == "__main__":
    main()
