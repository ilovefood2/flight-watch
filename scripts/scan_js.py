#!/usr/bin/env python3
"""Scan Trip.com for one-way nonstop business fares from Beijing or Shanghai to Toronto."""
import json
import os
import random
import re
import shutil
import sys
import time
from datetime import datetime

from playwright.sync_api import sync_playwright

from watch import (GOOGLE_ROUTE_FOR_TRIP, TRIP_ROUTES, departure_dates, make_alert,
                   matching_price, price_key)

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


def url(dc, ac, dep):
    return (f"https://ca.trip.com/flights/showfarefirst?dcity={dc}&acity={ac}"
            f"&ddate={dep}&triptype=ow&class=c&quantity=1"
            f"&nonstoponly=on&locale=en-CA&curr=CAD")


def google_leads(limit, targets):
    """Recheck the lowest matching Google one-way prices on Trip.com."""
    if limit <= 0:
        return []
    try:
        prices = json.load(open(GOOGLE_STATE)).get("prices", {})
    except (OSError, json.JSONDecodeError):
        return []
    rows = []
    for dc, ac, dep in targets:
        origin, dest = GOOGLE_ROUTE_FOR_TRIP[dc, ac]
        price = prices.get(price_key(origin, dest, dep))
        if price is not None:
            rows.append((price, (dc, ac, dep)))
    rows.sort()
    return [target for _, target in rows[:limit]]


def build_targets(cursor):
    full = [(dc, ac, dep) for dep in departure_dates() for dc, ac in TRIP_ROUTES]
    if not full:
        return [], 0
    # Resume at the first unswept itinerary. With a fixed stride, cheap
    # Shanghai leads could consume the budget before the Beijing rows on every run.
    leads = google_leads(PER_RUN // 2, full)
    targets, seen = list(leads), set(leads)
    cursor %= len(full)
    for _ in range(len(full)):
        if len(targets) >= PER_RUN:
            break
        target = full[cursor]
        cursor = (cursor + 1) % len(full)
        if target not in seen:
            seen.add(target)
            targets.append(target)
    print(f"{len(full)} itineraries in window; this run does {len(targets)} "
          f"({len(leads)} following Google's cheapest, {len(targets)-len(leads)} sweeping)")
    return targets, cursor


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
    targets, next_cursor = build_targets(state.get("sweep_cursor", 0))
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
            for dc, ac, dep in targets:
                attempts += 1
                search_url = url(dc, ac, dep)
                page = ctx.new_page()
                try:
                    price, airlines, status = scrape(page, search_url)
                except Exception as exc:  # One failed search should not stop the sweep.
                    print(f"  ! {dc}->{ac} {dep}: {type(exc).__name__}", file=sys.stderr)
                    price, airlines, status = None, [], "timeout"
                finally:
                    page.close()

                if price is None:
                    if status == "no-nonstop":
                        no_service += 1
                    else:
                        misses += 1
                    continue

                key = price_key(dc, ac, dep)
                new[key] = price
                if matching_price(price):
                    alert = make_alert(dc, ac, dep, price, old.get(key), search_url)
                    alert.update(source="Trip.com", airlines=airlines)
                    alerts.append(alert)
                print(f"  business {dc}->{ac} {dep}  CA${price:,}")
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
               "sweep_cursor": next_cursor, "prices": new}, open(STATE_PATH, "w"), indent=1, sort_keys=True)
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
