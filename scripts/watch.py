"""The active round-trip fare watch, shared by both scanners and renderers."""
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


# Each round-trip search needs a concrete return. Revisit later dates as this
# forward search window moves, instead of imposing a maximum stay on travelers.
LOOKAHEAD_DAYS = 365
DEPARTURES = tuple(sorted(
    (START + timedelta(days=i) for i in range((END - START).days + 1)),
    key=lambda d: (d.day, d.month),
))
# 37 is coprime to 366. Each departure visits every stay length once per
# cycle, with short and long stays interleaved from the first batch.
STAYS = tuple((14 + 37 * i) % (LOOKAHEAD_DAYS + 1) for i in range(LOOKAHEAD_DAYS + 1))


def search_window():
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    return max(START, today), today + timedelta(days=LOOKAHEAD_DAYS)


def valid_dates(dep, ret, window):
    try:
        outbound, inbound = date.fromisoformat(dep), date.fromisoformat(ret)
    except (TypeError, ValueError):
        return False
    first, last_return = window
    return first <= outbound <= END and outbound <= inbound <= last_return


def sweep_targets(routes, cursor, limit, window, excluded=()):
    """Advance a stable cursor over dates and markets without allocating the full grid."""
    first, last_return = window
    last_departure = min(END, last_return)
    if first > last_departure or limit <= 0:
        return [], cursor
    total = len(DEPARTURES) * len(routes) * len(STAYS)
    targets = []
    for _ in range(total):
        slot, route_index = divmod(cursor, len(routes))
        sweep, dep_index = divmod(slot, len(DEPARTURES))
        cursor = (cursor + 1) % total
        dep = DEPARTURES[dep_index]
        if not first <= dep <= last_departure:
            continue
        stay = STAYS[(sweep + dep_index) % len(STAYS)]
        ret = dep + timedelta(days=stay)
        if ret > last_return:
            continue
        target = (*routes[route_index], dep.isoformat(), ret.isoformat())
        if target not in excluded:
            targets.append(target)
            if len(targets) == limit:
                break
    return targets, cursor


def price_key(origin, dest, dep, ret):
    return f"roundtrip|business|{origin}-{dest}|{dep}|{ret}"


def make_alert(origin, dest, dep, ret, price, prev, url, mu_unpriced=False):
    return {
        "trip_type": "roundtrip", "cabin": "business", "cabin_zh": "商务",
        "origin": origin, "dest": dest, "route": f"{CITY[origin]}→{CITY[dest]}→{CITY[origin]}",
        "dep": dep, "ret": ret, "price": price, "prev": prev, "url": url,
        "mu_unpriced": mu_unpriced, "why": f"低于 CA${PRICE_LIMIT:,}",
    }


def matching_price(price):
    return type(price) in (int, float) and 0 < price < PRICE_LIMIT


def cad(amount):
    return f"{amount:,.2f}".removesuffix(".00")
