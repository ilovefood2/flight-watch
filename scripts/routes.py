"""Toronto, Shanghai and Beijing round-trip markets for each fare source."""
import os


def monitored_routes(setting, toronto, shanghai, beijing):
    routes = [(toronto, shanghai), (shanghai, toronto),
              (toronto, beijing), (beijing, toronto)]
    # Older installations pin the original Shanghai-only routes in .env.
    # Keep any extra configured markets alongside the four required directions.
    for route in os.environ.get(setting, "").split(","):
        if route.strip():
            origin, destination = route.strip().split("-")
            pair = (origin.strip(), destination.strip())
            if pair not in routes:
                routes.append(pair)
    return routes
