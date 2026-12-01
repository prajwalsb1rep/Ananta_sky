from dataclasses import dataclass
from datetime import date
import re

@dataclass(frozen=True)
class Hunt:
    origin: str
    destination: str
    departure: date
    deadline: date
    nonstop: bool = False
    target: int | None = None

    def validate(self, today: date):
        if not all(re.fullmatch(r"[A-Z]{3}", x) for x in (self.origin, self.destination)):
            raise ValueError("Use three-letter airport codes")
        if self.origin == self.destination:
            raise ValueError("Airports must differ")
        if not today <= self.deadline < self.departure:
            raise ValueError("Booking deadline must be today or later and before departure")
        if self.target is not None and self.target <= 0:
            raise ValueError("Target must be positive INR")
        return self

@dataclass(frozen=True)
class Offer:
    price: int
    airline: str
    flight: str
    departure_time: str
    stops: int
    source_url: str | None = None
    provider_search_id: str | None = None

def choose_offer(data: dict, hunt: Hunt) -> Offer | None:
    if data.get("error"):
        raise RuntimeError("Flight provider returned an error")
    metadata = data.get("search_metadata", {})
    if metadata.get("status") != "Success":
        raise RuntimeError("Flight provider did not report success")
    offers = []
    for item in data.get("best_flights", []) + data.get("other_flights", []):
        legs = item.get("flights") or []
        price = item.get("price")
        if type(price) is not int or price <= 0 or not legs:
            continue
        first, last = legs[0], legs[-1]
        dep, arr = first.get("departure_airport", {}), last.get("arrival_airport", {})
        if dep.get("id") != hunt.origin or arr.get("id") != hunt.destination:
            continue
        if str(dep.get("time", ""))[:10] != hunt.departure.isoformat():
            continue
        if any(leg.get("travel_class") != "Economy" for leg in legs):
            continue
        stops = len(legs) - 1
        if hunt.nonstop and stops:
            continue
        offers.append(Offer(price, str(first.get("airline", "Unknown")),
                            str(first.get("flight_number", "Unknown")),
                            str(dep.get("time")), stops))
    return min(offers, key=lambda offer: offer.price, default=None)

def decide(hunt: Hunt, offer: Offer, prior_low: int | None, today: date) -> str | None:
    if today >= hunt.deadline:
        return "Booking deadline: review the best eligible fare currently found."
    if hunt.target is not None and offer.price <= hunt.target:
        return "Your target fare has been met."
    if prior_low is not None and prior_low - offer.price >= max(300, (prior_low + 9)//10):
        return "A meaningful new observed low has appeared."
    return None
