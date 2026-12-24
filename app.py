"""
KarachiMove — Complete Standalone Python Web Application (Flask + SQLite + Leaflet)
===================================================================================
Runs 100% with Python (zero Node.js / npm required).

Run in VS Code:
    pip install -r requirements.txt
    python app.py
Then open http://localhost:3000
"""

from collections import OrderedDict
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Optional

from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request
import requests

from data import (
    HISTORICAL_FLOOD_ZONES,
    KARACHI_CENTER,
    KARACHI_PLACES,
    OFFICIAL_REFERENCE_LINKS,
    PLACE_CATEGORIES,
    VERIFIED_TRANSIT_CORRIDORS,
    VERIFIED_TRANSIT_STOPS,
)
import db

load_dotenv(Path(__file__).resolve().parent / ".env")

PORT = int(os.environ.get("PORT", "3000"))
USER_AGENT = "KarachiMove-Python/1.0 (Student Transit Web App; https://karachimove.local)"
MAX_CACHE_ENTRIES = 200

app = Flask(__name__)
db.init_db()

# Thread-safe in-memory caches and Nominatim rate limiter (>= 1.1s spacing)
_cache_lock = threading.Lock()
_geocode_cache: "OrderedDict[str, tuple[float, dict[str, Any]]]" = OrderedDict()
_weather_cache: Optional[tuple[float, dict[str, Any]]] = None

_nominatim_lock = threading.Lock()
_last_nominatim_call = 0.0

WMO_LABELS = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Foggy",
    48: "Hazy fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    80: "Light rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    99: "Severe thunderstorm",
}

GEMINI_SYSTEM_INSTRUCTION = """You are KarachiMove Guide, a practical, strictly factual transportation assistant for daily commuters in Karachi, Pakistan.

Language capability:
- Respond fluently in English, Urdu (اردو), or Roman Urdu — automatically matching the language the user writes in, or following their explicit language preference if provided.

Strict accuracy & responsibility rules:
1. Ground EVERY claim about current traffic, road closures, construction, road damage, weather, flooding, community reports, official notices, or crime statistics STRICTLY in the retrieved data provided below.
2. NEVER invent live traffic conditions, road closures, flood warnings, crime percentages, accident reports, or arrival guarantees.
3. If live traffic telemetry is unavailable, say so clearly and refer only to retrieved community or official notices (with verification status).
4. Clearly distinguish official notices, unverified community reports, historical flood-prone zones (NOT active floods), and static transit corridor info (Green Line BRT PKR 15–55, Breeze Card PKR 100, Peoples Bus R-1/R-2 base fare PKR 80 up to 15 km — no live GTFS tracking).
5. Never guarantee that any route is safe or label an entire neighborhood as safe/dangerous.
6. Keep responses concise, structured, and practical."""


def is_valid_coord(lat: float, lng: float) -> bool:
    return 24.2 <= lat <= 25.8 and 66.2 <= lng <= 68.0


def set_geocode_cache(key: str, value: dict[str, Any], ttl_seconds: int) -> None:
    with _cache_lock:
        if key in _geocode_cache:
            _geocode_cache.pop(key)
        elif len(_geocode_cache) >= MAX_CACHE_ENTRIES:
            _geocode_cache.popitem(last=False)
        _geocode_cache[key] = (time.time() + ttl_seconds, value)


def get_geocode_cache(key: str) -> Optional[dict[str, Any]]:
    with _cache_lock:
        entry = _geocode_cache.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if expires_at <= time.time():
            _geocode_cache.pop(key, None)
            return None
        return value


def nominatim_get(url: str, params: dict[str, Any]) -> requests.Response:
    """Honor Nominatim's 1 req/sec public usage policy."""
    global _last_nominatim_call
    with _nominatim_lock:
        elapsed = time.time() - _last_nominatim_call
        if elapsed < 1.1:
            time.sleep(1.1 - elapsed)
        _last_nominatim_call = time.time()
        return requests.get(
            url,
            params=params,
            headers={"User-Agent": USER_AGENT, "Accept-Language": "en"},
            timeout=8,
        )


def fetch_karachi_weather() -> dict[str, Any]:
    """Fetch live Karachi weather via Open-Meteo (zero API key required)."""
    global _weather_cache
    now = time.time()
    with _cache_lock:
        if _weather_cache and _weather_cache[0] > now:
            return _weather_cache[1]

    resp = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": KARACHI_CENTER[0],
            "longitude": KARACHI_CENTER[1],
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,rain,weather_code,wind_speed_10m",
            "hourly": "temperature_2m,precipitation_probability,precipitation",
            "timezone": "Asia/Karachi",
            "forecast_days": 2,
        },
        headers={"User-Agent": USER_AGENT},
        timeout=8,
    )
    resp.raise_for_status()
    data = resp.json()

    current = data.get("current", {})
    hourly = data.get("hourly", {})
    times = hourly.get("time", [])
    temps = hourly.get("temperature_2m", [])
    probs = hourly.get("precipitation_probability", [])
    precips = hourly.get("precipitation", [])

    current_time = current.get("time", "")
    start_idx = 0
    if current_time:
        for idx, t in enumerate(times):
            if t >= current_time:
                start_idx = idx
                break

    next_24h = []
    for offset, t in enumerate(times[start_idx : start_idx + 24]):
        i = start_idx + offset
        next_24h.append(
            {
                "time": t[11:16],
                "tempC": temps[i] if i < len(temps) else 0,
                "precipMm": precips[i] if i < len(precips) else 0,
                "precipProbPct": probs[i] if i < len(probs) else 0,
            }
        )

    code = current.get("weather_code")
    result = {
        "available": True,
        "source": "Open-Meteo Weather API (Karachi 24.86°N, 67.00°E)",
        "fetchedAt": datetime.now(timezone.utc).isoformat(),
        "temperatureC": current.get("temperature_2m"),
        "feelsLikeC": current.get("apparent_temperature"),
        "humidityPct": current.get("relative_humidity_2m"),
        "windKph": current.get("wind_speed_10m"),
        "precipitationMm": current.get("precipitation"),
        "rainMm": current.get("rain"),
        "weatherCode": code,
        "conditionLabel": WMO_LABELS.get(code, f"Weather code {code}")
        if isinstance(code, int)
        else "Current conditions",
        "next24hPrecipMm": round(sum(h["precipMm"] or 0 for h in next_24h), 1),
        "next24hMaxProbPct": max((h["precipProbPct"] or 0 for h in next_24h), default=0),
        "hourlyForecast": next_24h[:12],
    }
    with _cache_lock:
        _weather_cache = (now + 600, result)
    return result


def safe_weather() -> dict[str, Any]:
    try:
        return fetch_karachi_weather()
    except requests.RequestException:
        return {
            "available": False,
            "source": "Open-Meteo Weather API",
            "fetchedAt": datetime.now(timezone.utc).isoformat(),
            "error": "Live weather feed is currently unreachable.",
        }


def build_data_guide_reply(
    question: str,
    language: str,
    weather_data: Optional[dict[str, Any]],
    active_route: dict[str, Any],
    reports: list[dict[str, Any]],
    notices: list[dict[str, Any]],
    sources_used: list[str],
) -> str:
    """Strictly grounded Built-in Data Guide responder (English, Urdu, Roman Urdu)."""
    q = question.lower()
    is_urdu = bool(re.search(r"[\u0600-\u06FF]", question)) or language == "ur"
    is_roman_urdu = not is_urdu and (
        language == "roman-ur"
        or bool(
            re.search(
                r"\b(kya|hai|hain|mein|mausam|barish|raasta|rasta|sarak|sadak|kitna|kitni|abhi|haal|surat|batao|bataen|kaun|kaha|kahan|jaana|jana|safar)\b",
                q,
            )
        )
    )

    asks_weather = bool(re.search(r"weather|rain|forecast|temp|wind|humidity|barish|mausam|موسم|بارش|درجہ حرارت", q))
    asks_route = bool(re.search(r"route|direction|distance|time|drive|walk|bike|raasta|rasta|safar|راستہ|فاصلہ", q))
    asks_transit = bool(re.search(r"bus|brt|green line|orange line|peoples bus|pink bus|fare|kiraya|transit|بس|کرایہ", q))
    asks_reports = bool(re.search(r"report|traffic|closure|flood|water|safety|road|alert|sarak|sadak|سڑک|رپورٹ|ٹریفک|سیلاب", q))
    show_all = not (asks_weather or asks_route or asks_transit or asks_reports)

    lines: list[str] = []

    if is_urdu:
        if show_all or asks_weather:
            if weather_data and weather_data.get("available"):
                lines.append(
                    f"موجودہ موسم (Open-Meteo): {weather_data.get('conditionLabel')}، درجہ حرارت {weather_data.get('temperatureC')}°C، نمی {weather_data.get('humidityPct')}%، ہوا {weather_data.get('windKph')} km/h، اگلے 24 گھنٹوں میں متوقع بارش {weather_data.get('next24hPrecipMm')} mm ({weather_data.get('next24hMaxProbPct')}% امکان)۔"
                )
            else:
                lines.append("موسم کی تازہ معلومات فی الحال دستیاب نہیں ہیں۔")
        if show_all or asks_route:
            if active_route.get("origin") and active_route.get("destination"):
                lines.append(
                    f"منتخب راستہ (OSRM): {active_route['origin']} سے {active_route['destination']} تک فاصلہ {active_route.get('distanceKm', 'N/A')} km اور تخمینہ وقت {active_route.get('durationMin', 'N/A')} منٹ ہے (لائیو ٹریفک شامل نہیں)۔"
                )
            else:
                lines.append("کوئی راستہ منتخب نہیں ہے۔ Map یا Directions پیج سے روانگی اور منزل منتخب کریں۔")
        if show_all or asks_reports:
            lines.append("لائیو ٹریفک فیڈ منسلک نہیں ہے، اس لیے کوئی فرضی ٹریفک معلومات نہیں دی جا رہی۔")
            if notices:
                lines.append(
                    f"سرکاری اعلانات ({len(notices)}): "
                    + "؛ ".join(f"{n['title']} ({n['area']})" for n in notices[:3])
                )
            if reports:
                lines.append(
                    f"کمیونٹی رپورٹس ({len(reports)}): "
                    + "؛ ".join(
                        f"{r['location']} [{r['verification_status']}]: {r['category'].replace('_', ' ')}"
                        for r in reports[:3]
                    )
                )
            else:
                lines.append("فی الحال کوئی کمیونٹی سڑک یا سیلاب رپورٹ درج نہیں ہے۔")
        if asks_transit:
            lines.append(
                "گرین لائن BRT (عبداللہ چوک تا نمائش): کرایہ 15–55 روپے (Breeze کارڈ 100 روپے)، پیپلز بس R-1/R-2 بیس کرایہ 80 روپے (15 کلومیٹر تک)۔ لائیو بس ٹریکنگ منسلک نہیں ہے۔"
            )
            sources_used.append("Static published BRT/PBS transit reference")
        lines.append("نوٹ: یہ بلٹ ان ڈیٹا گائیڈ موڈ ہے۔ مکمل Gemini AI چیٹ کے لیے `.env` میں GEMINI_API_KEY شامل کریں۔")

    elif is_roman_urdu:
        if show_all or asks_weather:
            if weather_data and weather_data.get("available"):
                lines.append(
                    f"Mausam (Open-Meteo live): {weather_data.get('conditionLabel')}, {weather_data.get('temperatureC')}°C, humidity {weather_data.get('humidityPct')}%, hawa {weather_data.get('windKph')} km/h. Agle 24 ghanton mein expected barish: {weather_data.get('next24hPrecipMm')} mm (max chance {weather_data.get('next24hMaxProbPct')}%)."
                )
            else:
                lines.append("Abhi live mausam data available nahi hai.")
        if show_all or asks_route:
            if active_route.get("origin") and active_route.get("destination"):
                lines.append(
                    f"Selected Route (OSRM): {active_route['origin']} se {active_route['destination']} tak {active_route.get('distanceKm', 'N/A')} km, estimated {active_route.get('durationMin', 'N/A')} min (live traffic shamil nahi)."
                )
            else:
                lines.append("Abhi koi route select nahi hai. Map ya Directions page se start aur destination select karein.")
        if show_all or asks_reports:
            lines.append("Live traffic feed connected nahi hai, is liye koi fake traffic status nahi dikhaya jata.")
            if reports:
                lines.append(
                    f"Community Reports ({len(reports)}): "
                    + "; ".join(
                        f"{r['location']} [{r['verification_status']}] — {r['category'].replace('_', ' ')}"
                        for r in reports[:3]
                    )
                )
            else:
                lines.append("Filhal SQLite database mein koi community report darj nahi hai.")
        if asks_transit:
            lines.append(
                "Green Line BRT (Abdullah Chowk ↔ Numaish): fare PKR 15–55 (Breeze Card PKR 100). Peoples Bus R-1/R-2: base fare PKR 80 (up to 15 km). Live GTFS/bus GPS connected nahi hai."
            )
            sources_used.append("Static published BRT/PBS transit reference")
        lines.append("Note: Yeh Built-in Data Guide live app data dikha raha hai. Full Gemini AI ke liye `.env` mein GEMINI_API_KEY set karein.")

    else:
        if show_all or asks_weather:
            if weather_data and weather_data.get("available"):
                lines.append(
                    f"**Live Karachi Weather (Open-Meteo):** {weather_data.get('conditionLabel')}, {weather_data.get('temperatureC')}°C, humidity {weather_data.get('humidityPct')}%, wind {weather_data.get('windKph')} km/h. Next 24h expected rainfall: {weather_data.get('next24hPrecipMm')} mm (max probability {weather_data.get('next24hMaxProbPct')}%)."
                )
            else:
                lines.append("**Live Weather:** Open-Meteo is temporarily unavailable.")
        if show_all or asks_route:
            if active_route.get("origin") and active_route.get("destination"):
                lines.append(
                    f"**Active Route (OSRM):** {active_route['origin']} → {active_route['destination']} — {active_route.get('distanceKm', 'N/A')} km, estimated {active_route.get('durationMin', 'N/A')} min baseline (no live traffic delays applied)."
                )
            else:
                lines.append("**Active Route:** No route currently selected. Choose origin and destination on the **Map** or **Directions** page.")
        if show_all or asks_reports:
            lines.append("**Traffic Telemetry:** No live traffic flow feed is connected, so KarachiMove never invents traffic speeds or congestion.")
            if notices:
                lines.append(
                    f"**Official Notices ({len(notices)}):** "
                    + " | ".join(f"{n['title']} — {n['area']} ({n['source']})" for n in notices[:3])
                )
            if reports:
                lines.append(
                    f"**Community Reports ({len(reports)} in SQLite):** "
                    + " | ".join(
                        f"{r['location']} [{r['verification_status']}] ({r['category'].replace('_', ' ')}) — {r['description']}"
                        for r in reports[:4]
                    )
                )
            else:
                lines.append("**Community Reports:** No road, flood, or safety reports have been submitted yet.")
        if asks_transit:
            lines.append(
                "**Static Public Transit Reference (no live GPS/GTFS):** Green Line BRT (Abdullah Chowk ↔ Numaish, PKR 15–55, Breeze Card PKR 100); Peoples Bus R-1 (Khokrapar → Malir → Shahrah-e-Faisal → Tower/Dockyard, PKR 80 base up to 15 km); PBS R-2 (Power House → NIPA → Indus Hospital, PKR 80 base)."
            )
            sources_used.append("Static published BRT/PBS transit reference")
        lines.append(
            "_Built-in Data Guide mode — strictly summarizing live retrieved app data. Full conversational Gemini AI activates automatically once GEMINI_API_KEY is added to `.env`._"
        )

    return "\n\n".join(lines)


# ---------------------------------------------------------------------------
# HTML Page Routes (Jinja2)
# ---------------------------------------------------------------------------

@app.context_processor
def inject_globals():
    return {
        "gemini_ready": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        "current_year": datetime.now().year,
    }


@app.get("/")
def page_map():
    return render_template(
        "map.html",
        active_page="map",
        places=KARACHI_PLACES,
        categories=PLACE_CATEGORIES,
        transit_stops=VERIFIED_TRANSIT_STOPS,
        transit_corridors=VERIFIED_TRANSIT_CORRIDORS,
        flood_zones=HISTORICAL_FLOOD_ZONES,
        reports=db.list_reports(),
        karachi_center=KARACHI_CENTER,
    )


@app.get("/home")
def page_home():
    return render_template(
        "home.html",
        active_page="home",
        weather=safe_weather(),
        counts=db.get_report_counts(),
        recent_reports=db.list_reports()[:5],
        corridors=VERIFIED_TRANSIT_CORRIDORS,
        official_links=OFFICIAL_REFERENCE_LINKS,
    )


@app.get("/routes")
def page_routes():
    return render_template(
        "routes.html",
        active_page="routes",
        places=KARACHI_PLACES,
        corridors=VERIFIED_TRANSIT_CORRIDORS,
        reports=db.list_reports(),
        karachi_center=KARACHI_CENTER,
    )


@app.get("/reports")
def page_reports():
    return render_template(
        "reports.html",
        active_page="reports",
        reports=db.list_reports(collection="road"),
        places=KARACHI_PLACES,
    )


@app.get("/floods")
def page_floods():
    return render_template(
        "floods.html",
        active_page="floods",
        weather=safe_weather(),
        reports=db.list_reports(collection="flood"),
        flood_zones=HISTORICAL_FLOOD_ZONES,
        places=KARACHI_PLACES,
    )


@app.get("/safety")
def page_safety():
    return render_template(
        "safety.html",
        active_page="safety",
        reports=db.list_reports(collection="safety"),
        official_links=OFFICIAL_REFERENCE_LINKS,
        places=KARACHI_PLACES,
    )


@app.get("/assistant")
def page_assistant():
    return render_template(
        "assistant.html",
        active_page="assistant",
        weather=safe_weather(),
        counts=db.get_report_counts(),
    )


@app.get("/about")
def page_about():
    return render_template(
        "about.html",
        active_page="about",
        gemini_active=bool(os.environ.get("GEMINI_API_KEY", "").strip()),
        counts=db.get_report_counts(),
        official_links=OFFICIAL_REFERENCE_LINKS,
    )


# ---------------------------------------------------------------------------
# JSON API Routes
# ---------------------------------------------------------------------------

@app.get("/api/health")
def api_health():
    return jsonify({"status": "ok", "runtime": "python-flask-sqlite", "time": datetime.now(timezone.utc).isoformat()})


@app.get("/api/config-status")
def api_config_status():
    return jsonify(
        {
            "gemini": bool(os.environ.get("GEMINI_API_KEY", "").strip()),
            "osrm": True,
            "nominatim": True,
            "openMeteo": True,
            "sqlite": True,
        }
    )


@app.get("/api/places")
def api_places():
    category = str(request.args.get("category", "all")).strip().lower()
    q = str(request.args.get("q", "")).strip().lower()
    items = KARACHI_PLACES
    if category and category != "all":
        items = [p for p in items if p["category"] == category]
    if q:
        items = [
            p
            for p in items
            if q in p["name"].lower() or q in p["area"].lower() or q in p.get("description", "").lower()
        ]
    return jsonify({"places": items})


@app.get("/api/reports")
def api_list_reports():
    collection = request.args.get("collection")
    category = request.args.get("category")
    return jsonify({"reports": db.list_reports(collection=collection, category=category)})


@app.post("/api/reports")
def api_create_report():
    payload = request.get_json(silent=True) or {}
    try:
        created = db.create_report(payload)
        return jsonify({"report": created}), 201
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.delete("/api/reports/<int:report_id>")
def api_delete_report(report_id: int):
    if db.delete_report(report_id):
        return jsonify({"deleted": True, "id": report_id})
    return jsonify({"error": "Report not found."}), 404


@app.get("/api/geocode")
def api_geocode():
    q = str(request.args.get("q", "")).strip()[:140]
    if len(q) < 2:
        return jsonify({"error": "Search query must be at least 2 characters.", "results": []}), 400

    cache_key = q.lower()
    cached = get_geocode_cache(cache_key)
    if cached:
        return jsonify(cached)

    try:
        upstream = nominatim_get(
            "https://nominatim.openstreetmap.org/search",
            {
                "format": "json",
                "addressdetails": 1,
                "limit": 7,
                "countrycodes": "pk",
                "viewbox": "66.55,25.40,67.55,24.65",
                "bounded": 0,
                "q": q if "karachi" in q.lower() else f"{q}, Karachi",
            },
        )
        if upstream.status_code == 429:
            return jsonify({"error": "Location search is temporarily busy. Please try again in a moment.", "results": []}), 429
        if not upstream.ok:
            return jsonify({"error": "Public location search is temporarily unavailable.", "results": []}), 502

        results = []
        for item in upstream.json():
            try:
                lat, lng = float(item["lat"]), float(item["lon"])
            except (KeyError, TypeError, ValueError):
                continue
            addr = item.get("address") or {}
            area = addr.get("suburb") or addr.get("neighbourhood") or addr.get("city_district") or addr.get("town") or "Karachi"
            display_name = item.get("display_name", "")
            results.append(
                {
                    "name": item.get("name") or display_name.split(",")[0].strip(),
                    "displayName": display_name,
                    "lat": lat,
                    "lng": lng,
                    "area": area,
                    "source": "nominatim",
                }
            )
        payload = {"source": "OpenStreetMap Nominatim", "results": results}
        set_geocode_cache(cache_key, payload, ttl_seconds=1800)
        return jsonify(payload)
    except requests.RequestException:
        return jsonify({"error": "Unable to reach OpenStreetMap location search right now.", "results": []}), 502


@app.get("/api/reverse-geocode")
def api_reverse_geocode():
    try:
        lat = float(request.args.get("lat", ""))
        lng = float(request.args.get("lng", ""))
    except ValueError:
        return jsonify({"error": "Invalid coordinates."}), 400
    if not is_valid_coord(lat, lng):
        return jsonify({"error": "Coordinates are outside the Karachi coverage area."}), 400

    cache_key = f"rev:{lat:.4f},{lng:.4f}"
    cached = get_geocode_cache(cache_key)
    if cached:
        return jsonify(cached)

    try:
        upstream = nominatim_get(
            "https://nominatim.openstreetmap.org/reverse",
            {"format": "json", "lat": lat, "lon": lng, "zoom": 16, "addressdetails": 1},
        )
        if not upstream.ok:
            return jsonify({"error": "Reverse geocoding temporarily unavailable."}), upstream.status_code
        data = upstream.json()
        addr = data.get("address") or {}
        display_name = data.get("display_name", "")
        short_name = (
            data.get("name")
            or addr.get("road")
            or addr.get("neighbourhood")
            or addr.get("suburb")
            or (display_name.split(",")[0].strip() if display_name else f"{lat:.4f}, {lng:.4f}")
        )
        area = addr.get("suburb") or addr.get("neighbourhood") or addr.get("city_district") or "Karachi"
        payload = {
            "name": short_name,
            "displayName": display_name or short_name,
            "area": area,
            "lat": lat,
            "lng": lng,
            "source": "OpenStreetMap Nominatim",
        }
        set_geocode_cache(cache_key, payload, ttl_seconds=3600)
        return jsonify(payload)
    except requests.RequestException:
        return jsonify({"error": "Reverse geocoding service is temporarily unavailable."}), 502


@app.get("/api/route")
def api_route():
    mode = str(request.args.get("mode", "car")).lower()
    try:
        origin_lat = float(request.args.get("originLat", ""))
        origin_lng = float(request.args.get("originLng", ""))
        dest_lat = float(request.args.get("destLat", ""))
        dest_lng = float(request.args.get("destLng", ""))
    except ValueError:
        return jsonify({"available": False, "routes": [], "error": "Invalid coordinates."}), 400

    if not is_valid_coord(origin_lat, origin_lng) or not is_valid_coord(dest_lat, dest_lng):
        return jsonify({"available": False, "routes": [], "error": "Origin and destination must be within Karachi."}), 400

    if mode == "transit":
        return jsonify(
            {
                "available": False,
                "provider": "No GTFS transit routing feed connected",
                "mode": "transit",
                "note": "No live GTFS transit routing feed is connected. Review the static Green Line BRT & Peoples Bus corridors shown on the map.",
                "routes": [],
            }
        )

    profile = "foot" if mode == "walk" else "driving"
    try:
        upstream = requests.get(
            f"https://router.project-osrm.org/route/v1/{profile}/{origin_lng},{origin_lat};{dest_lng},{dest_lat}",
            params={"alternatives": "true", "overview": "full", "geometries": "geojson", "steps": "true"},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        if not upstream.ok:
            return jsonify({"available": False, "routes": [], "error": "Routing service temporarily unavailable."}), 502
        data = upstream.json()
        raw_routes = data.get("routes") or []
        if data.get("code") != "Ok" or not raw_routes:
            return jsonify({"available": False, "routes": [], "error": "No road route found between these points."}), 404

        routes = []
        for idx, r in enumerate(raw_routes):
            leg = (r.get("legs") or [{}])[0]
            steps = []
            for s in (leg.get("steps") or [])[:30]:
                maneuver = s.get("maneuver") or {}
                action = maneuver.get("type", "continue")
                mod = f" {maneuver['modifier']}" if maneuver.get("modifier") else ""
                road = f" onto {s['name']}" if s.get("name") else ""
                steps.append(
                    {
                        "instruction": f"{action.capitalize()}{mod}{road}",
                        "distanceMeters": round(s.get("distance", 0)),
                        "durationSeconds": round(s.get("duration", 0)),
                    }
                )
            coords = [[lat, lng] for lng, lat in (r.get("geometry") or {}).get("coordinates", [])]
            summary = f"Via {leg['summary']}" if leg.get("summary") else ("Recommended route" if idx == 0 else f"Alternative route {idx}")
            routes.append(
                {
                    "id": f"osrm-{idx}",
                    "summary": summary,
                    "distanceMeters": round(r.get("distance", 0)),
                    "durationSeconds": round(r.get("duration", 0)),
                    "coordinates": coords,
                    "steps": steps,
                }
            )

        note = (
            "Computed via OSRM road network (car baseline). Actual motorcycle timings depend on Karachi traffic."
            if mode == "motorcycle"
            else "Computed via OSRM pedestrian routing on OpenStreetMap data."
            if mode == "walk"
            else "Computed via OSRM on OpenStreetMap roads. Estimated duration does NOT include live traffic congestion."
        )
        return jsonify({"available": True, "provider": "OSRM (OpenStreetMap Routing)", "mode": mode, "note": note, "routes": routes})
    except requests.RequestException:
        return jsonify({"available": False, "routes": [], "error": "Unable to reach OSRM routing service right now."}), 502


@app.get("/api/weather")
def api_weather():
    data = safe_weather()
    return jsonify(data), (200 if data.get("available") else 502)


@app.get("/api/traffic")
def api_traffic():
    return jsonify(
        {
            "available": False,
            "provider": None,
            "message": "Live traffic flow telemetry is not connected. KarachiMove never generates fake live traffic.",
            "lastChecked": datetime.now(timezone.utc).isoformat(),
        }
    )


@app.post("/api/assistant")
def api_assistant():
    body = request.get_json(silent=True) or {}
    message = str(body.get("message", "")).strip()
    if not message:
        return jsonify({"error": "Please enter a travel question."}), 400

    language = str(body.get("language", "auto"))
    active_route = body.get("activeRoute") or {}
    weather_data = safe_weather()
    reports = db.list_reports()[:25]
    notices = db.list_notices()[:15]

    sources_used: list[str] = []
    if weather_data.get("available"):
        sources_used.append("Open-Meteo Weather API")
    if reports:
        sources_used.append("SQLite community reports")
    if notices:
        sources_used.append("SQLite official notices")
    if active_route.get("origin") and active_route.get("destination"):
        sources_used.append("Active OSRM route")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        reply = build_data_guide_reply(
            question=message,
            language=language,
            weather_data=weather_data,
            active_route=active_route,
            reports=reports,
            notices=notices,
            sources_used=sources_used,
        )
        sources_used.append("Built-in Data Guide (local mode)")
        return jsonify({"reply": reply, "sourcesUsed": list(dict.fromkeys(sources_used)), "mode": "data-guide"})

    try:
        from google import genai

        client = genai.Client(api_key=api_key)
        prompt = "\n\n".join(
            [
                "=== RETRIEVED APPLICATION DATA ===",
                f"Live Karachi Weather: {weather_data}",
                "TrafficService: Live traffic flow telemetry is NOT connected.",
                f"Active Route: {active_route}" if active_route else "Active Route: none selected.",
                f"Community Reports (SQLite): {reports}",
                f"Official Notices (SQLite): {notices}",
                f"Language preference: {language}",
                f"Commuter question: {message}",
            ]
        )
        interaction = client.interactions.create(
            model="gemini-helium",
            input=prompt,
            system_instruction=GEMINI_SYSTEM_INSTRUCTION,
            generation_config={"thinking_level": "low"},
            store=False,
        )
        reply = (interaction.output_text or "").strip()
        if not reply:
            return jsonify({"error": "The assistant returned an empty reply."}), 502
        return jsonify({"reply": reply, "sourcesUsed": list(dict.fromkeys(sources_used)), "mode": "gemini"})
    except Exception as exc:
        print(f"Gemini API error: {exc}")
        return jsonify({"error": "Unable to reach the Gemini AI assistant right now."}), 500


if __name__ == "__main__":
    print(f"KarachiMove (Python/Flask) running at http://localhost:{PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False)
