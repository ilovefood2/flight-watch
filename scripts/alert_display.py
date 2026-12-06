"""Display business fares from the two scanners, including saved alerts."""
from urllib.parse import urlsplit


def business_alerts(data):
    return [alert for alert in data.get("alerts", []) if alert.get("cabin") == "business"]


def booking_site(url):
    host = urlsplit(url).hostname
    return {
        "ca.trip.com": "Trip.com",
        "www.google.com": "Google Flights",
    }.get(host, "报价页面")
