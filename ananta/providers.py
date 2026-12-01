import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from .core import Hunt, Offer, choose_offer

def request_json(url, body=None):
    # Avoid logging URLs: provider secrets may be embedded in them.
    try:
        req = Request(url, data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=20) as res:
            return json.load(res)
    except Exception:
        raise RuntimeError("External service request failed") from None

def fetch(hunt: Hunt) -> Offer | None:
    params = dict(engine="google_flights", departure_id=hunt.origin,
                  arrival_id=hunt.destination, outbound_date=hunt.departure.isoformat(),
                  type=2, adults=1, travel_class=1, stops=1 if hunt.nonstop else 0,
                  currency="INR", gl="in", hl="en", no_cache="true",
                  api_key=os.environ["SERPAPI_API_KEY"])
    data = request_json("https://serpapi.com/search.json?" + urlencode(params))
    return choose_offer(data, hunt)

def search_link(hunt: Hunt) -> str:
    query = f"one way economy flights {hunt.origin} to {hunt.destination} {hunt.departure.isoformat()}"
    if hunt.nonstop:
        query += " nonstop"
    return "https://www.google.com/travel/flights?" + urlencode({"q": query, "curr": "INR", "hl": "en"})

def notify(message: str):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    chat = os.environ["TELEGRAM_CHAT_ID"]
    data = request_json(f"https://api.telegram.org/bot{token}/sendMessage",
                        {"chat_id": chat, "text": message, "link_preview_options": {"is_disabled": True}})
    if not data.get("ok"):
        raise RuntimeError("Telegram rejected the message")
