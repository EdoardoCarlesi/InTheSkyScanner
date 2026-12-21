import html
import os
from datetime import datetime, timedelta

import folium
import requests
import streamlit as st
from streamlit_folium import st_folium

from airports import AIRPORTS_BY_IATA, MAJOR_AIRPORTS, get_airports
from flights import format_flight, get_secret, google_flights_link, search_flights

API_BASE_URL = "https://rest.bandsintown.com"
ARTIST_ID = "1281830"  # Nanowar of Steel
AIRPORT_RADIUS_KM = 150


@st.cache_data(ttl=3600)
def fetch_events(app_id):
    """Upcoming events with valid coordinates and date. Raises on HTTP/API errors."""
    response = requests.get(
        f"{API_BASE_URL}/artists/id_{ARTIST_ID}/events",
        params={"app_id": app_id, "date": "upcoming"},
        timeout=15,
    )
    response.raise_for_status()
    events = response.json()
    if not isinstance(events, list):  # Bandsintown returns an error object for bad app_id etc.
        raise ValueError(f"Unexpected Bandsintown response: {events}")

    cities = []
    for event in events:
        venue = event.get("venue") or {}
        try:
            lat, lng = float(venue["latitude"]), float(venue["longitude"])
            show_date = datetime.strptime(event["datetime"][:10], "%Y-%m-%d").date()
        except (KeyError, TypeError, ValueError):
            continue
        offers = event.get("offers") or []
        cities.append({
            "city": venue.get("city", ""),
            "country": venue.get("country", ""),
            "venue": venue.get("name", ""),
            "date": show_date,
            "lat": lat,
            "lng": lng,
            "ticket_url": offers[0].get("url", "") if offers else "",
        })
    return cities


def ticket_link(c):
    return f"[TICKET]({c['ticket_url']})" if c["ticket_url"] else "Tickets unavailable"


def build_map(cities, departure_airport, show_routes):
    center_lat = sum(c["lat"] for c in cities) / len(cities)
    center_lng = sum(c["lng"] for c in cities) / len(cities)
    m = folium.Map(location=[center_lat, center_lng], zoom_start=5)

    if departure_airport:
        folium.Marker(
            location=[departure_airport["lat"], departure_airport["lng"]],
            popup=html.escape(f"DEPARTURE: {departure_airport['name']} ({departure_airport['iata']})"),
            icon=folium.Icon(color="green", icon="play"),
        ).add_to(m)

    for c in cities:
        folium.Marker(
            location=[c["lat"], c["lng"]],
            popup="<br>".join(html.escape(s) for s in (c["venue"], f"{c['city']}, {c['country']}", str(c["date"]))),
            icon=folium.Icon(color="red", icon="info-sign"),
        ).add_to(m)

        if show_routes:
            for ap in get_airports(c["lat"], c["lng"], AIRPORT_RADIUS_KM):
                folium.Marker(
                    location=[ap["lat"], ap["lng"]],
                    popup=f"Airport: {html.escape(ap['name'])}<br>IATA: {ap['iata']}<br>Dist: {ap['distance']:.1f} km",
                    icon=folium.Icon(color="blue", icon="plane"),
                ).add_to(m)
                folium.PolyLine(
                    locations=[[departure_airport["lat"], departure_airport["lng"]], [ap["lat"], ap["lng"]]],
                    color="green",
                    weight=2,
                    opacity=0.7,
                ).add_to(m)
    return m


def render_events_table(cities):
    st.dataframe(
        [
            {"Date": c["date"], "City": c["city"], "Country": c["country"], "Venue": c["venue"], "Tickets": c["ticket_url"] or None}
            for c in cities
        ],
        column_config={"Tickets": st.column_config.LinkColumn("Tickets", display_text="Buy tickets")},
        hide_index=True,
        width="stretch",
    )


def render_flights(cities, departure_airport):
    dep_iata = departure_airport["iata"]
    st.subheader(f"✈️ Flights from {departure_airport['city']} ({dep_iata})")
    st.caption("Round trips leave the day before each show and return the day after. Prices are per adult.")

    for c in cities:
        dep_date = (c["date"] - timedelta(days=1)).isoformat()
        ret_date = (c["date"] + timedelta(days=1)).isoformat()
        with st.container(border=True):
            st.markdown(f"#### {c['city']}, {c['country']}")
            st.caption(f"🎸 {c['venue']} · 📅 {c['date']:%a %d %b %Y} · {ticket_link(c)}")

            airports = get_airports(c["lat"], c["lng"], AIRPORT_RADIUS_KM)
            if not airports:
                st.info(f"No known airport within {AIRPORT_RADIUS_KM} km of this venue.")
            for ap in airports:
                st.markdown(f"**{dep_iata} → {ap['iata']}** · {ap['name']} ({ap['distance']:.0f} km from venue)")
                if ap["iata"] == dep_iata:
                    st.success("This show is near your departure airport, so you don't need a flight.")
                    continue
                link = google_flights_link(dep_iata, ap["iata"], dep_date, ret_date)
                with st.spinner(f"Searching {dep_iata} → {ap['iata']}..."):
                    flights = search_flights(dep_iata, ap["iata"], dep_date, ret_date)
                if flights:
                    st.markdown("\n".join(f"- [{format_flight(f)}]({link})" for f in flights[:3]))
                else:
                    st.markdown(f"No prices from the API. [Search on Google Flights ↗]({link})")


def reset_search():
    st.session_state.flight_search_done = False


st.set_page_config(page_title="In The Sky Scanner", page_icon="✈️", layout="wide")
st.session_state.setdefault("flight_search_done", False)

# Options are IATA codes (None = no selection), sorted by their display label.
airport_label = {ap["iata"]: f"{ap['city']} ({ap['iata']}) - {ap['name']}" for ap in MAJOR_AIRPORTS}
airport_choices = [None] + sorted(airport_label, key=airport_label.get)

with st.sidebar:
    st.header("Plan your trip")
    departure_iata = st.selectbox(
        "Departure airport",
        airport_choices,
        format_func=lambda iata: airport_label[iata] if iata else "Select an airport",
        key="departure_iata",
        on_change=reset_search,
        help="Type to search by city, code or airport name.",
    )
    departure_airport = AIRPORTS_BY_IATA.get(departure_iata)
    if st.button("🔍 Search flights", type="primary", disabled=departure_airport is None, width="stretch"):
        st.session_state.flight_search_done = True
    st.caption(f"We search the 3 nearest airports within {AIRPORT_RADIUS_KM} km of each show.")

show_flights = st.session_state.flight_search_done and departure_airport is not None

logo_path = os.path.join(os.path.dirname(__file__), "static", "logo.png")
if os.path.exists(logo_path):
    st.image(logo_path, width=600)
else:
    st.title("In The Sky Scanner")

try:
    cities = fetch_events(get_secret("BANDSINTOWN_APP_ID", "test"))
except (requests.RequestException, ValueError) as e:
    st.error(f"Could not load events: {e}")
    st.stop()

if not cities:
    st.warning("No upcoming shows with a known location.")
    st.stop()

st.subheader(f"🎤 {len(cities)} upcoming shows")
if departure_airport is None:
    st.info("👈 Pick your departure airport in the sidebar to find flights to each show.")

# returned_objects=[] stops map pans/zooms from rerunning the script (and re-running flight searches).
st_folium(build_map(cities, departure_airport, show_flights), height=500, use_container_width=True, returned_objects=[])
st.caption("🔴 Shows · 🟢 Your departure airport · 🔵 Airports near each show (after searching)")

render_events_table(cities)

if show_flights:
    render_flights(cities, departure_airport)
