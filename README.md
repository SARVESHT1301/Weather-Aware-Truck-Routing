# Weather-Aware Truck Routing

A full-stack **React + TypeScript + Django** logistics decision-support application that helps commercial truck drivers and dispatchers select the safest, most time-efficient route by combining multi-route directions, arrival-time weather forecasts, and load-weight risk escalation rules.

---

## Key Features

- **Flexible Origin & Destination Selection:** Enter locations via text search (geocoded via OpenStreetMap Nominatim), direct `latitude, longitude` coordinates, or by clicking and dragging **Origin** and **Destination** pins directly on the interactive MapLibre map.
- **Multi-Route Comparison:** Fetches up to **3 distinct route alternatives** using Mapbox Directions (with automatic fallback to OSRM).
- **Arrival-Synced Weather Sampling:** Samples checkpoints every **10, 25, or 50 miles** along each route, calculates exact estimated arrival times (ETAs) from cumulative segment durations, and queries hourly wind, rain, and snowfall forecasts from **Open-Meteo**.
- **Load-Aware Risk Engine:** Evaluates each checkpoint against severe weather thresholds and escalates hazard ratings dynamically based on trailer load weight (`lb`).
- **Safety-First Route Recommendation:** Ranks routes deterministically across `No Travel` miles, `Severe` miles, `High` miles, average risk score, and total travel duration.
- **0–48 Hour Corridor Weather Heatmap:** Interactive MapLibre heatmap overlay with a 48-hour forecast time-scrubber to visualize storm progression across the trip corridor.
- **Simulated Storm Demo & CSV Export:** Built-in storm simulation mode to test heavy-load rerouting on demand, plus one-click `.csv` trip report downloads.

---

## Weather & Load Risk Rules

### Base Weather Thresholds
Each checkpoint is classified using the worst-case severity across wind speed, rainfall rate, and snowfall rate:

| Condition | Low (1) | Moderate (2) | High (3) | Severe (4) | No Travel (5) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Wind Speed** | `< 25 mph` | `25–34 mph` | `35–44 mph` | `45–54 mph` | `≥ 55 mph` |
| **Rain Rate** | `< 0.10 in/hr` | `0.10–0.25 in/hr` | `0.25–0.50 in/hr` | `0.50–1.00 in/hr` | `> 1.00 in/hr` |
| **Snow Rate** | `< 0.50 in/hr` | `0.50–1.00 in/hr` | `1.00–2.00 in/hr` | `2.00–3.00 in/hr` | `> 3.00 in/hr` |

### Load-Weight Escalation Overrides
High crosswinds disproportionately impact heavy commercial loads:
- **Wind `≥ 55 mph`** → **No Travel** (all load weights)
- **Wind `45–54 mph` + Load `> 30,000 lb`** → Escalates from *Severe* to **No Travel**
- **Wind `35–44 mph` + Load `> 40,000 lb`** → Escalates from *High* to **Severe**

### Route Ranking Priority
Routes are ranked in strict lexicographic order:
1. Fewest **No Travel** miles
2. Fewest **Severe** miles
3. Fewest **High** miles
4. Lowest **average checkpoint risk score**
5. Shortest **travel duration**

---

## Tech Stack

- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, MapLibre GL (`react-map-gl`), Axios
- **Backend:** Python, Django 5.2, Django REST Framework, WhiteNoise, Gunicorn
- **External Services:**
  - **Routing:** Mapbox Directions API / OSRM Public API
  - **Geocoding:** OpenStreetMap Nominatim
  - **Weather Forecasts:** Open-Meteo Hourly Forecast API
  - **Vector Map Tiles:** OpenFreeMap (`liberty` style)

---

## Project Structure

```text
Weather-Aware Truck Routing/
├── backend/
│   ├── config/
│   │   ├── settings.py        # Django & CORS/DRF configuration
│   │   ├── urls.py            # Root URL routing
│   │   └── wsgi.py            # Production WSGI entrypoint
│   ├── routing/
│   │   ├── geo_utils.py       # Haversine distance & ETA checkpoint interpolation
│   │   ├── risk_engine.py     # Weather thresholds, load rules & route ranking
│   │   ├── services.py        # Geocoding, OSRM/Mapbox, Open-Meteo & heatmap grid
│   │   ├── views.py           # POST /api/routes/ endpoint
│   │   └── tests.py           # Automated unit tests for risk & routing logic
│   ├── .env.example
│   ├── manage.py
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.tsx            # Trip form, pin controls, route cards & CSV export
│   │   ├── RouteMap.tsx       # MapLibre map, draggable pins, checkpoints & heatmap
│   │   ├── types.ts           # TypeScript API interfaces
│   │   └── main.tsx
│   ├── .env.example
│   ├── package.json
│   └── vite.config.ts
└── README.md
```

---

## Local Setup & Installation

### Prerequisites
- Python 3.11+
- Node.js 18+ and npm

### 1. Backend Setup (Django)

```bash
cd backend
python -m venv venv

# Activate virtual environment:
# Windows:
venv\Scripts\activate
# macOS / Linux:
source venv/bin/activate

pip install -r requirements.txt
cp .env.example .env
python manage.py runserver
```
The API will run at `http://127.0.0.1:8000/`.

### 2. Frontend Setup (React + Vite)

Open a second terminal:

```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```
Open **`http://localhost:5173/`** in your browser.

---

## Environment Variables

### `backend/.env`
```env
DJANGO_SECRET_KEY=replace-with-a-secure-random-key
DJANGO_DEBUG=True
ALLOWED_HOSTS=localhost,127.0.0.1
CORS_ALLOW_ALL_ORIGINS=True
CORS_ALLOWED_ORIGINS=http://localhost:5173
# Optional: Leave blank to use OSRM automatically
MAPBOX_ACCESS_TOKEN=
```

### `frontend/.env`
```env
VITE_API_URL=http://localhost:8000/api/routes/
```

---

## Running Tests

**Backend Unit Tests (Weather thresholds, load escalations, ETA interpolation & ranking):**
```bash
cd backend
python manage.py test
```

**Frontend Type-Check & Build:**
```bash
cd frontend
npx tsc --noEmit
npm test
npm run build
```

---

## API Reference

### `POST /api/routes/`

**Request Payload:**
```json
{
  "origin": "Houston, TX",
  "destination": "Atlanta, GA",
  "departure_time": "2026-12-07T08:00",
  "load_weight": 42000,
  "interval_miles": 25,
  "simulate_storm": false
}
```

**Response Summary:**
Returns `routes` (up to 3 ranked route objects with `summary`, `recommended` boolean, `geometry`, and arrival-synced `checkpoints`) and `heatmap_frames` (49 hourly `[lat, lon, intensity]` grids from `+0h` to `+48h`).