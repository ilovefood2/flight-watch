#!/usr/bin/env python3
"""Scan Trip.com for nonstop round-trip business fares from Beijing or Shanghai to Toronto."""
import json
import os
import random
import re
import shutil
import sys
import time
from datetime import datetime

from playwright.sync_api import sync_playwright

from watch import (GOOGLE_ROUTE_FOR_TRIP, TRIP_ROUTES, make_alert,
                   matching_price, price_key, search_window, sweep_targets, valid_dates)

STATE_PATH = os.environ.get("JS_STATE_PATH", "state/prices_js.json")
GOOGLE_STATE = os.environ.get("STATE_PATH", "state/prices.json")
ALERTS_PATH = os.environ.get("ALERTS_PATH", "alerts.json")

# A browser query costs ~40s, so each run takes a thin slice of the window.
PER_RUN = int(os.environ.get("JS_PER_RUN", 16))
NAV_TIMEOUT = int(os.environ.get("JS_NAV_TIMEOUT", 120)) * 1000
SETTLE_MAX = int(os.environ.get("JS_SETTLE_MAX", 70))

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/156.0.0.0 Safari/537.36")
PRICE_RE = re.compile(r"CAD\s?(\d[\d,]*(?:\.\d{2})?)")
CHEAPEST_RE = re.compile(r"Cheapest\s*\n\s*CAD\s?(\d[\d,]*(?:\.\d{2})?)")
NO_SERVICE_RE = re.compile(
    r"no available flights found|No direct flights found", re.I)
AIRLINE_RE = re.compile(
    r"(Air Canada|Air China|China Eastern(?: Airlines)?|China Southern(?: Airlines)?|"
    r"Hainan Airlines|Xiamen Air)")


def url(dc, ac, dep, ret):
    return (f"https://ca.trip.com/flights/showfarefirst?dcity={dc}&acity={ac}"
            f"&ddate={dep}&rdate={ret}&triptype=rt&class=c&quantity=1"
            f"&nonstoponly=on&locale=en-CA&curr=CAD")


def google_leads(limit, window):
    """Recheck dated Google round-trip quotes from the current watch."""
    if limit <= 0:
        return []
    try:
        with open(GOOGLE_STATE) as history:
            prices = json.load(history).get("prices", {})
    except (OSError, json.JSONDecodeError):
        return []
    markets = {"-".join(airports): cities for cities, airports in GOOGLE_ROUTE_FOR_TRIP.items()}
    rows = []
    for key, price in prices.items():
        parts = key.split("|")
        if len(parts) != 5 or parts[:2] != ["roundtrip", "business"]:
            continue
        market, dep, ret = parts[2:]
        if market in markets and valid_dates(dep, ret, window):
            rows.append((price, (*markets[market], dep, ret)))
    rows.sort()
    return [target for _, target in rows[:limit]]


def build_targets(cursor):
    window = search_window()
    leads = google_leads(PER_RUN // 2, window)
    targets, next_cursor = sweep_targets(TRIP_ROUTES, cursor, PER_RUN - len(leads), window, leads)
    return leads + targets, next_cursor


def scrape(page, u):
    """(cheapest CAD, airlines seen) for one search, or (None, []).

    Trip.com paints the page shell long before the fares arrive, so poll for
    the price text rather than trusting a fixed sleep - the Pi is slow enough
    that a fixed wait either truncates results or wastes most of a minute.
    """
    page.goto(u, timeout=NAV_TIMEOUT, wait_until="domcontentloaded")
    seg = ""
    for _ in range(SETTLE_MAX // 5):
        page.wait_for_timeout(5000)
        body = page.inner_text("body")
        idx = body.find("Departures to")
        if idx < 0:
            continue
        seg = body[idx:idx + 1500]
        # Poll the RESULTS SECTION, not the whole page: Trip.com paints
        # prices into the footer and promos long before the fare list
        # arrives, so a body-wide check returns an empty segment.
        if PRICE_RE.search(seg):
            break
    if not seg:
        return None, [], "timeout"
    # "no nonstop on this route/date" is a real answer, not a scrape failure.
    # Conflating the two made a run of genuinely serviceless dates look like
    # the scraper had been blocked.
    if NO_SERVICE_RE.search(seg):
        return None, [], "no-nonstop"
    m = CHEAPEST_RE.search(seg) or PRICE_RE.search(seg)
    if not m:
        return None, [], "timeout"
    return (float(m.group(1).replace(",", "")),
            sorted(set(AIRLINE_RE.findall(seg))), "ok")


def main():
    state = {}
    if os.path.exists(STATE_PATH):
        try:
            state = json.load(open(STATE_PATH))
        except (json.JSONDecodeError, OSError):
            state = {}

    old = state.get("prices", {})
    targets, next_cursor = build_targets(state.get("roundtrip_cursor", 0))
    new, alerts = dict(old), []
    attempts = misses = no_service = 0

    exe = shutil.which("chromium") or shutil.which("chromium-browser")
    if not exe:
        print("no chromium found", file=sys.stderr)
        return 1

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=exe, headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"])
        ctx = browser.new_context(locale="en-CA", user_agent=UA,
                                  viewport={"width": 1400, "height": 1200})
        try:
            for dc, ac, dep, ret in targets:
                attempts += 1
                search_url = url(dc, ac, dep, ret)
                page = ctx.new_page()
                try:
                    price, airlines, status = scrape(page, search_url)
                except Exception as exc:  # One failed search should not stop the sweep.
                    print(f"  ! {dc}->{ac} {dep} / {ret}: {type(exc).__name__}", file=sys.stderr)
                    price, airlines, status = None, [], "timeout"
                finally:
                    page.close()

                if price is None:
                    if status == "no-nonstop":
                        no_service += 1
                    else:
                        misses += 1
                    continue

                key = price_key(dc, ac, dep, ret)
                new[key] = price
                if matching_price(price):
                    alert = make_alert(dc, ac, dep, ret, price, old.get(key), search_url)
                    alert.update(source="Trip.com", airlines=airlines)
                    alerts.append(alert)
                print(f"  business {dc}->{ac} {dep} / {ret}  CA${price:,}")
                time.sleep(random.uniform(2, 5))
        finally:
            browser.close()

    # Every query failing means Trip.com stopped rendering for us, which looks
    # identical to "nothing is cheap" unless we say so.
    scraped = attempts - no_service
    blocked = scraped > 0 and misses == scraped
    alerts.sort(key=lambda a: a["price"])
    os.makedirs(os.path.dirname(STATE_PATH) or ".", exist_ok=True)
    json.dump({"updated": datetime.now().astimezone().isoformat(timespec="seconds"),
               "roundtrip_cursor": next_cursor, "prices": new}, open(STATE_PATH, "w"), indent=1, sort_keys=True)
    json.dump({"alerts": alerts, "blocked": blocked, "hard_blocked": blocked,
               "soft_blocked": False, "attempts": attempts, "failures": misses,
               "no_service": no_service,
               "canary": f"{scraped - misses}/{scraped}"},
              open(ALERTS_PATH, "w"), indent=1, ensure_ascii=False)
    print(f"\nattempts={attempts} priced={attempts - misses - no_service} "
          f"no-nonstop={no_service} misses={misses} "
          f"alerts={len(alerts)} blocked={blocked}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
