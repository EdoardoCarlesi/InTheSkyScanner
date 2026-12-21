"""Flight search via SerpApi (Google Flights) with a RapidAPI Skyscanner fallback.

Both searches return a list of normalized flights:
    {"price": number|None, "currency": str, "duration": minutes|None,
     "stops": int|None, "airlines": [str]}
"""
import os
from urllib.parse import quote

import requests
import streamlit as st

SKYSCANNER_HOST = "skyscanner-skyscanner-flight-search-v1.p.rapidapi.com"
CURRENCY = "USD"


def get_secret(name, default=None):
    """Read from .streamlit/secrets.toml, falling back to environment variables."""
    try:
        if name in st.secrets:
            return st.secrets[name]
    except FileNotFoundError:  # no secrets.toml at all
        pass
    return os.environ.get(name, default)


class FlightSearchError(Exception):
    """Raised inside cached functions so failures are NOT cached by st.cache_data."""


def google_flights_link(dep_iata, arr_iata, outbound_date, return_date):
    q = quote(f"{dep_iata} to {arr_iata} {outbound_date} to {return_date}")
    return f"https://www.google.com/travel/flights?hl=en&q={q}"


@st.cache_data(ttl=300)
def serpapi_searches_left(_api_key):
    """Remaining SerpApi searches (the account endpoint does not consume quota)."""
    try:
        response = requests.get("https://serpapi.com/account", params={"api_key": _api_key}, timeout=10)
        response.raise_for_status()
        return response.json().get("plan_searches_left", 0)
    except (requests.RequestException, ValueError) as e:
        print(f"[SerpAPI] Account check failed: {e}")
        return 0


@st.cache_data(ttl=86400)
def search_serpapi(departure_iata, arrival_iata, outbound_date, return_date, _api_key):
    params = {
        "engine": "google_flights",
        "api_key": _api_key,
        "departure_id": departure_iata,
        "arrival_id": arrival_iata,
        "outbound_date": outbound_date,
        "return_date": return_date,
        "currency": CURRENCY,
        "hl": "en",
    }
    try:
        response = requests.get("https://serpapi.com/search", params=params, timeout=30)
        response.raise_for_status()
        data = response.json()
    except (requests.RequestException, ValueError) as e:
        raise FlightSearchError(f"SerpAPI: {e}") from e

    currency = data.get("search_parameters", {}).get("currency", CURRENCY)
    flights = []
    for item in data.get("best_flights", []) + data.get("other_flights", []):
        legs = item.get("flights", [])
        flights.append({
            "price": item.get("price"),
            "currency": currency,
            "duration": item.get("total_duration"),
            "stops": max(len(legs) - 1, 0) if legs else None,
            "airlines": sorted({leg["airline"] for leg in legs if leg.get("airline")}),
        })
    return flights


@st.cache_data(ttl=86400)
def search_rapidapi(departure_iata, arrival_iata, outbound_date, return_date, _api_key):
    headers = {
        "X-RapidAPI-Key": _api_key,
        "X-RapidAPI-Host": SKYSCANNER_HOST,
        "Content-Type": "application/x-www-form-urlencoded",
    }
    data = {
        "inboundDate": return_date,
        "cabinClass": "economy",
        "children": 0,
        "infants": 0,
        "country": "US",
        "currency": CURRENCY,
        "locale": "en-US",
        "originPlace": f"{departure_iata}-sky",
        "destinationPlace": f"{arrival_iata}-sky",
        "outboundDate": outbound_date,
        "adults": 1,
    }
    try:
        response = requests.post(
            f"https://{SKYSCANNER_HOST}/apiservices/pricing/v1.0", headers=headers, data=data, timeout=30
        )
        if response.status_code != 201:
            raise FlightSearchError(f"RapidAPI: session create returned {response.status_code}")
        session_key = response.headers.get("Location", "").rstrip("/").split("/")[-1]
        if not session_key:
            raise FlightSearchError("RapidAPI: no session key")
        poll = requests.get(
            f"https://{SKYSCANNER_HOST}/apiservices/pricing/uk2/v1.0/{session_key}",
            headers=headers,
            params={"pageIndex": 0, "pageSize": 10},
            timeout=30,
        )
        poll.raise_for_status()
        result = poll.json()
    except (requests.RequestException, ValueError) as e:
        raise FlightSearchError(f"RapidAPI: {e}") from e

    flights = []
    for item in result.get("Itineraries", []):
        options = item.get("PricingOptions") or [{}]
        flights.append({
            "price": options[0].get("Price"),
            "currency": CURRENCY,
            "duration": None,
            "stops": None,
            "airlines": [],
        })
    return flights


def search_flights(departure_iata, arrival_iata, outbound_date, return_date):
    """Try SerpApi first, then RapidAPI. Returns a (possibly empty) list of flights."""
    serp_key = get_secret("SERPAPI_API_KEY")
    if serp_key and serpapi_searches_left(serp_key) > 0:
        try:
            flights = search_serpapi(departure_iata, arrival_iata, outbound_date, return_date, serp_key)
            if flights:
                return flights
        except FlightSearchError as e:
            print(f"[Flights] {e}")

    rapid_key = get_secret("RAPIDAPI_KEY")
    if rapid_key:
        try:
            return search_rapidapi(departure_iata, arrival_iata, outbound_date, return_date, rapid_key)
        except FlightSearchError as e:
            print(f"[Flights] {e}")
    return []


def format_flight(flight):
    parts = [f"{flight['price']} {flight['currency']}" if flight["price"] is not None else "Price N/A"]
    if flight["duration"]:
        parts.append(f"{flight['duration'] // 60}h {flight['duration'] % 60}m")
    if flight["stops"] is not None:
        parts.append("direct" if flight["stops"] == 0 else f"{flight['stops']} stop(s)")
    parts.append(", ".join(flight["airlines"]) or "Multiple airlines")
    return " | ".join(parts)
