"""Display business fares from the two scanners, including saved alerts."""
from urllib.parse import urlsplit

from watch import GOOGLE_ROUTES, TRIP_ROUTES, departure_dates, matching_price


def business_alerts(data):
    dates = set(departure_dates())
    return [a for a in data.get("alerts", [])
            if a.get("trip_type") == "oneway" and a.get("cabin") == "business"
            and (a.get("origin"), a.get("dest")) in GOOGLE_ROUTES + TRIP_ROUTES
            and a.get("dep") in dates and matching_price(a.get("price"))]


def booking_site(url):
    host = urlsplit(url).hostname
    return {
        "ca.trip.com": "Trip.com",
        "www.google.com": "Google Flights",
    }.get(host, "报价页面")
