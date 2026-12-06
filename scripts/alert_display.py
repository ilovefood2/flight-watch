"""Display business fares from the two scanners, including saved alerts."""
from urllib.parse import urlsplit

from watch import GOOGLE_ROUTES, TRIP_ROUTES, matching_price, search_window, valid_dates


def business_alerts(data):
    window = search_window()
    return [a for a in data.get("alerts", [])
            if a.get("trip_type") == "roundtrip" and a.get("cabin") == "business"
            and (a.get("origin"), a.get("dest")) in GOOGLE_ROUTES + TRIP_ROUTES
            and valid_dates(a.get("dep"), a.get("ret"), window) and matching_price(a.get("price"))]


def booking_site(url):
    host = urlsplit(url).hostname
    return {
        "ca.trip.com": "Trip.com",
        "www.google.com": "Google Flights",
    }.get(host, "报价页面")
