# KarachiMove — Standalone Python Web App (`karachimove_python`)

A complete, self-contained **Python (Flask + SQLite + Jinja2 + Leaflet)** version of **KarachiMove – Smart Transport Assistant**. It requires **zero Node.js, zero npm, and zero API keys** for all core features!

## Features Included
- **Interactive Karachi Map (`/`)**: Leaflet + OpenStreetMap + Esri Satellite toggle, fullscreen, current location, bottom-right zoom, collapsible left sidebar with left-side search bar, category filters, and click-to-reverse-geocode.
- **Home Dashboard (`/home`)**: Live Open-Meteo Karachi weather, SQLite report counts, static Green Line BRT & Peoples Bus Service corridors, and honest traffic telemetry status.
- **Smart Route Finder (`/routes`)**: OSRM car/motorcycle/walking routing with alternative routes, polylines, distance, and estimated baseline duration.
- **Road & Traffic Reports (`/reports`)**: Submit, view, and delete community reports saved locally in SQLite (`karachimove.db`), transparently labeled `unverified`.
- **Flood Alerts & Live Weather (`/floods`)**: Live 12-hour Open-Meteo rainfall forecast, SQLite flood reports, and clearly labeled historical drainage reference zones.
- **Public Safety (`/safety`)**: Submit community safety notices to SQLite + official agency reference links (Karachi Traffic Police, PDMA Sindh, PMD, CPLC Karachi).
- **AI Travel Guide (`/assistant`)**: Works immediately in English, Urdu (`اردو`), and Roman Urdu using **Built-in Data Guide** mode backed by live weather, SQLite reports, and static BRT/PBS fares. Automatically upgrades to **Gemini AI** (`google-genai`) if you add `GEMINI_API_KEY` to `.env`.
- **About & Status (`/about`)**: Live configuration status for all providers.

## How to Run in VS Code (Pure Python)

```bash
cd karachimove_python

# 1. Create virtual environment
python -m venv .venv

# 2. Activate it
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS / Linux:
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run the web app
python app.py
```

Open **http://localhost:3000** in your browser.

## Optional: Enable Gemini AI
Copy `.env.example` to `.env` inside `karachimove_python/` and add your key:

```env
GEMINI_API_KEY="your_gemini_api_key_here"
```

Never commit `.env` to GitHub. Without a key, the app still runs fully using the **Built-in Data Guide**.
