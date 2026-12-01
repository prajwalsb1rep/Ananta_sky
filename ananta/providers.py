import json
from dataclasses import replace
import os
from urllib.parse import urlencode, urlsplit, parse_qs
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
    return parse_response(data, hunt)


def parse_response(data, hunt):
    # Refuse to label a foreign currency or mismatched query as an INR quote.
    params = data.get('search_parameters') or {}
    expected = {'currency':'INR', 'departure_id':hunt.origin, 'arrival_id':hunt.destination,
                'outbound_date':hunt.departure.isoformat()}
    if any(params.get(key) != val for key,val in expected.items()) or str(params.get('type')) != '2':
        raise RuntimeError('Provider search parameters do not match hunt')
    offer = choose_offer(data,hunt)
    if offer is None:
        return None
    metadata=data.get('search_metadata',{})
    link=metadata.get('google_flights_url','')
    try:
        parsed=urlsplit(link)
        # Only use Google's parameterized route/date search links, never arbitrary provider URLs.
        if not (parsed.scheme=='https' and parsed.netloc=='www.google.com' and
                parsed.path=='/travel/flights' and parse_qs(parsed.query).get('tfs')):
            link=None
    except (TypeError,ValueError):
        link=None
    return replace(offer, source_url=link, provider_search_id=str(metadata.get('id',''))[:100] or None)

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
