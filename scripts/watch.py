"""The active one-way fare watch, shared by both scanners and renderers."""
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

START = date(2027, 2, 1)
END = date(2027, 10, 31)
PRICE_LIMIT = 3000  # CAD, exclusive
GOOGLE_ROUTE_FOR_TRIP = {("bjs", "yto"): ("PEK", "YYZ"), ("sha", "yto"): ("PVG", "YYZ")}
GOOGLE_ROUTES = tuple(GOOGLE_ROUTE_FOR_TRIP.values())
TRIP_ROUTES = tuple(GOOGLE_ROUTE_FOR_TRIP)
CITY = {"PEK": "北京", "PVG": "上海", "YYZ": "多伦多",
        "bjs": "北京", "sha": "上海", "yto": "多伦多"}


def departure_dates():
    first = max(START, datetime.now(ZoneInfo("Asia/Shanghai")).date())
    return [(first + timedelta(days=n)).isoformat() for n in range((END - first).days + 1)]


def price_key(origin, dest, dep):
    return f"oneway|business|{origin}-{dest}|{dep}"


def make_alert(origin, dest, dep, price, prev, url, mu_unpriced=False):
    return {
        "trip_type": "oneway", "cabin": "business", "cabin_zh": "商务",
        "origin": origin, "dest": dest, "route": f"{CITY[origin]}→{CITY[dest]}",
        "dep": dep, "price": price, "prev": prev, "url": url,
        "mu_unpriced": mu_unpriced, "why": f"低于 CA${PRICE_LIMIT:,}",
    }


def matching_price(price):
    return type(price) in (int, float) and 0 < price < PRICE_LIMIT


def cad(amount):
    return f"{amount:,.2f}".removesuffix(".00")
