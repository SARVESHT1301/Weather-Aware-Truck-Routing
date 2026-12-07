import React, { useMemo, useState } from "react";
import axios from "axios";
import RouteMap from "./RouteMap";
import { Checkpoint, RouteAnalysisResponse, TruckRoute } from "./types";

const RAW_API_URL =
  import.meta.env.VITE_API_URL?.trim() ||
  (import.meta.env.DEV
    ? "http://localhost:8000/api/routes/"
    : "https://weather-aware-truck-routing-api-u4uk.onrender.com/api/routes/");

const API_URL = RAW_API_URL.endsWith("/api/routes/")
  ? RAW_API_URL
  : `${RAW_API_URL.replace(/\/+$/, "")}/api/routes/`;

function getDefaultLocalDateTime(): string {
  const now = new Date();
  now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
  return now.toISOString().slice(0, 16);
}

export interface LatLon {
  lat: number;
  lon: number;
}

export default function App() {
  const [origin, setOrigin] = useState<string>("Houston, TX");
  const [destination, setDestination] = useState<string>("Atlanta, GA");
  const [departureTime, setDepartureTime] = useState<string>(getDefaultLocalDateTime());
  const [loadWeight, setLoadWeight] = useState<number>(42000);
  const [intervalMiles, setIntervalMiles] = useState<number>(25);

  const [originCoords, setOriginCoords] = useState<LatLon | null>({
    lat: 29.7604,
    lon: -95.3698,
  });
  const [destinationCoords, setDestinationCoords] = useState<LatLon | null>({
    lat: 33.749,
    lon: -84.388,
  });
  const [pinTarget, setPinTarget] = useState<"origin" | "destination">("destination");

  const [routes, setRoutes] = useState<TruckRoute[]>([]);
  const [heatmapFrames, setHeatmapFrames] = useState<Record<string, [number, number, number][]> | null>(null);
  const [selectedRouteId, setSelectedRouteId] = useState<string | null>(null);
  const [selectedCheckpoint, setSelectedCheckpoint] = useState<Checkpoint | null>(null);
  const [isSimulated, setIsSimulated] = useState<boolean>(false);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string>("");

  const geocodeText = async (query: string): Promise<LatLon> => {
    if (!query.trim()) throw new Error("Enter a location before searching.");
    try {
      const resp = await axios.get("https://nominatim.openstreetmap.org/search", {
        params: { q: query, format: "json", limit: 1 },
        timeout: 10000,
      });
      if (resp.data?.length) {
        return {
          lat: parseFloat(resp.data[0].lat),
          lon: parseFloat(resp.data[0].lon),
        };
      }
      throw new Error(`No location found for "${query}". Check the spelling and try again.`);
    } catch (err) {
      if (err instanceof Error && err.message.startsWith("No location found")) {
        throw err;
      }
      throw new Error(`Could not search for "${query}". Check your connection and try again.`);
    }
  };

  const reverseGeocodeCoords = async (coords: LatLon): Promise<string> => {
    try {
      const resp = await axios.get("https://nominatim.openstreetmap.org/reverse", {
        params: { lat: coords.lat, lon: coords.lon, format: "json" },
        timeout: 10000,
      });
      const addr = resp.data?.address;
      const place =
        addr?.city || addr?.town || addr?.village || addr?.county || addr?.state;
      const state = addr?.state || addr?.country;
      if (place) {
        return state && state !== place ? `${place}, ${state}` : place;
      }
    } catch {
      throw new Error("The map pin was saved, but its place name could not be resolved.");
    }
    throw new Error("The map pin was saved, but its place name could not be resolved.");
  };

  const handleOriginBlur = async () => {
    try {
      const coords = await geocodeText(origin);
      setOriginCoords(coords);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not locate the origin.");
    }
  };

  const handleDestinationBlur = async () => {
    try {
      const coords = await geocodeText(destination);
      setDestinationCoords(coords);
      setError("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not locate the destination.");
    }
  };

  const handleSetOriginPin = async (coords: LatLon) => {
    setOriginCoords(coords);
    setOrigin(`${coords.lat.toFixed(4)}, ${coords.lon.toFixed(4)}`);
    try {
      setOrigin(await reverseGeocodeCoords(coords));
    } catch (err) {
      setError(err instanceof Error ? err.message : "The origin pin was saved.");
    }
  };

  const handleSetDestinationPin = async (coords: LatLon) => {
    setDestinationCoords(coords);
    setDestination(`${coords.lat.toFixed(4)}, ${coords.lon.toFixed(4)}`);
    try {
      setDestination(await reverseGeocodeCoords(coords));
    } catch (err) {
      setError(err instanceof Error ? err.message : "The destination pin was saved.");
    }
  };

  const handleMapClickPin = (coords: LatLon) => {
    if (pinTarget === "origin") {
      handleSetOriginPin(coords);
      setPinTarget("destination");
    } else {
      handleSetDestinationPin(coords);
    }
  };

  const fetchRoutes = async (simulateStorm = false) => {
    setLoading(true);
    setError("");
    setSelectedCheckpoint(null);

    try {
      const { data } = await axios.post<RouteAnalysisResponse>(
        API_URL,
        {
          origin,
          destination,
          origin_coords: originCoords,
          destination_coords: destinationCoords,
          departure_time: new Date(departureTime).toISOString(),
          load_weight: Number(loadWeight),
          interval_miles: Number(intervalMiles),
          simulate_storm: simulateStorm,
        },
        { timeout: 90000 }
      );

      const routeList = Array.isArray(data?.routes) ? data.routes : [];
      if (!routeList.length) {
        setError("No routes were returned by the server. Verify the backend API URL and try again.");
        return;
      }

      setRoutes(routeList);
      setHeatmapFrames(data.heatmap_frames ?? null);
      setIsSimulated(Boolean(data.simulated));
      const best = routeList.find((r) => r.recommended) || routeList[0];
      setSelectedRouteId(best ? best.id : null);
    } catch (err: unknown) {
      if (axios.isAxiosError(err)) {
        const message = err.response?.data?.error;
        if (err.code === "ECONNABORTED" || err.code === "ETIMEDOUT" || err.response?.status === 504) {
          setError("The routing or weather services timed out. Please try again.");
        } else if (!err.response) {
          setError("Cannot connect to the routing service. Check the backend and VITE_API_URL settings.");
        } else {
          setError(message || "Failed to calculate routes. Please check the locations and try again.");
        }
      } else {
        setError("Failed to calculate routes. Please check the locations and try again.");
      }
    } finally {
      setLoading(false);
    }
  };

  const selectedRoute = routes.find((r) => r.id === selectedRouteId) || null;
  const routeSummaries = useMemo(
    () => new Map(routes.map((route) => [route.id, route.summary])),
    [routes]
  );

  const handleDownloadReport = () => {
    if (!selectedRoute) return;
    const headers = [
      "Route",
      "Recommended",
      "Load Weight (lb)",
      "Checkpoint Mile",
      "Latitude",
      "Longitude",
      "ETA",
      "Risk Level",
      "Wind (mph)",
      "Rain (in/hr)",
      "Snow (in/hr)",
    ];
    const rows = selectedRoute.checkpoints.map((cp) => [
      selectedRoute.name,
      selectedRoute.recommended ? "Yes" : "No",
      loadWeight,
      cp.mile,
      cp.lat,
      cp.lon,
      cp.eta,
      cp.risk_level,
      cp.wind_mph,
      cp.rain_in_hr,
      cp.snow_in_hr,
    ]);

    const csvContent =
      "data:text/csv;charset=utf-8," +
      [headers.join(","), ...rows.map((r) => r.join(","))].join("\n");

    const link = document.createElement("a");
    link.setAttribute("href", encodeURI(csvContent));
    link.setAttribute(
      "download",
      `trip-report-${origin.replace(/[^a-z0-9]/gi, "_")}-to-${destination.replace(/[^a-z0-9]/gi, "_")}.csv`
    );
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
  };

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-[#0f131a] text-gray-100">
      {/* Left Control & Results Sidebar */}
      <div className="w-[400px] bg-[#141821] border-r border-gray-800 p-5 flex flex-col justify-between overflow-y-auto">
        <div>
          <h1 className="text-lg font-bold text-white mb-4">Weather-Aware Truck Routing</h1>

          <form
            onSubmit={(e) => {
              e.preventDefault();
              fetchRoutes(false);
            }}
            className="space-y-3.5"
          >
            {/* Origin Manual Input + Map Pin Selector */}
            <div>
              <div className="flex justify-between items-center mb-1">
                <label className="text-xs text-gray-400">Origin</label>
                <button
                  type="button"
                  onClick={() => setPinTarget("origin")}
                  className={`text-[10px] px-2 py-0.5 rounded border transition ${
                    pinTarget === "origin"
                      ? "bg-emerald-600/20 border-emerald-500 text-emerald-300 font-semibold"
                      : "bg-[#1b202c] border-gray-700 text-gray-400 hover:text-white"
                  }`}
                >
                  {pinTarget === "origin" ? "Click map to place Origin pin" : "Pin Origin on map"}
                </button>
              </div>
              <input
                type="text"
                required
                placeholder="e.g., Houston, TX"
                value={origin}
                onChange={(e) => {
                  setOrigin(e.target.value);
                  setOriginCoords(null);
                }}
                onBlur={handleOriginBlur}
                className="w-full bg-[#1b202c] border border-gray-700 rounded-md px-3 py-2 text-sm text-white focus:outline-none focus:border-emerald-500"
              />
            </div>

            {/* Destination Manual Input + Map Pin Selector */}
            <div>
              <div className="flex justify-between items-center mb-1">
                <label className="text-xs text-gray-400">Destination</label>
                <button
                  type="button"
                  onClick={() => setPinTarget("destination")}
                  className={`text-[10px] px-2 py-0.5 rounded border transition ${
                    pinTarget === "destination"
                      ? "bg-red-600/20 border-red-500 text-red-300 font-semibold"
                      : "bg-[#1b202c] border-gray-700 text-gray-400 hover:text-white"
                  }`}
                >
                  {pinTarget === "destination" ? "Click map to place Dest pin" : "Pin Dest on map"}
                </button>
              </div>
              <input
                type="text"
                required
                placeholder="e.g., Atlanta, GA"
                value={destination}
                onChange={(e) => {
                  setDestination(e.target.value);
                  setDestinationCoords(null);
                }}
                onBlur={handleDestinationBlur}
                className="w-full bg-[#1b202c] border border-gray-700 rounded-md px-3 py-2 text-sm text-white focus:outline-none focus:border-red-500"
              />
            </div>

            <div>
              <label className="block text-xs text-gray-400 mb-1">
                Departure (your local time)
              </label>
              <input
                type="datetime-local"
                required
                value={departureTime}
                onChange={(e) => setDepartureTime(e.target.value)}
                className="w-full bg-[#1b202c] border border-gray-700 rounded-md px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs text-gray-400 mb-1">Load weight (lb)</label>
                <input
                  type="number"
                  required
                  min={0}
                  value={loadWeight}
                  onChange={(e) => setLoadWeight(Number(e.target.value))}
                  className="w-full bg-[#1b202c] border border-gray-700 rounded-md px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
                />
              </div>

              <div>
                <label className="block text-xs text-gray-400 mb-1">Weather checkpoints</label>
                <select
                  value={intervalMiles}
                  onChange={(e) => setIntervalMiles(Number(e.target.value))}
                  className="w-full bg-[#1b202c] border border-gray-700 rounded-md px-3 py-2 text-sm text-white focus:outline-none focus:border-blue-500"
                >
                  <option value={10}>Every 10 mi</option>
                  <option value={25}>Every 25 mi</option>
                  <option value={50}>Every 50 mi</option>
                </select>
              </div>
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full bg-[#2f74f5] hover:bg-blue-600 text-white font-semibold py-2.5 rounded-md text-sm transition disabled:opacity-50"
            >
              {loading ? "Comparing routes..." : "Compare routes"}
            </button>

            <button
              type="button"
              disabled={loading}
              onClick={() => fetchRoutes(true)}
              className="w-full bg-[#1f2533] hover:bg-gray-700 border border-gray-700 text-gray-200 font-medium py-2.5 rounded-md text-sm transition disabled:opacity-50"
            >
              Run simulated storm demo
            </button>
          </form>

          {error && (
            <div className="mt-3 p-2.5 rounded bg-red-950/70 border border-red-700 text-xs text-red-200">
              {error}
            </div>
          )}

          {/* Route Comparison Cards */}
          {routes.length > 0 && (
            <div className="mt-5 space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-gray-400 uppercase tracking-wider">
                  Route Options ({routes.length})
                </span>
                {selectedRoute && (
                  <button
                    type="button"
                    onClick={handleDownloadReport}
                    className="text-xs bg-gray-800 hover:bg-gray-700 text-blue-400 border border-gray-700 px-2.5 py-1 rounded"
                  >
                    Download Trip Report (.csv)
                  </button>
                )}
              </div>
              {!routes.some((route) => route.recommended) && (
                <p className="rounded border border-red-800 bg-red-950/60 p-2 text-xs text-red-200">
                  No route is recommended because every option includes No Travel miles.
                </p>
              )}

              {routes.map((route) => {
                const isSelected = route.id === selectedRouteId;
                const summary = routeSummaries.get(route.id) ?? route.summary;
                return (
                  <div
                    key={route.id}
                    onClick={() => {
                      setSelectedRouteId(route.id);
                      setSelectedCheckpoint(null);
                    }}
                    className={`p-3 rounded-lg border cursor-pointer transition ${
                      isSelected
                        ? "border-blue-500 bg-[#1c2536]"
                        : "border-gray-800 bg-[#191e29] hover:border-gray-700"
                    }`}
                  >
                    <div className="flex items-center justify-between mb-1.5">
                      <span className="font-bold text-sm text-white">{route.name}</span>
                      <div className="flex items-center gap-1.5">
                        {isSimulated && (
                          <span className="bg-amber-600/30 text-amber-300 border border-amber-600/50 text-[10px] px-1.5 py-0.5 rounded">
                            SIMULATED
                          </span>
                        )}
                        {route.recommended && (
                          <span className="bg-emerald-600 text-white text-[10px] font-bold px-2 py-0.5 rounded">
                            RECOMMENDED
                          </span>
                        )}
                      </div>
                    </div>

                    <div className="text-xs text-gray-300 space-y-1">
                      <div>
                        Distance: <strong>{summary.total_miles} mi</strong> · Time:{" "}
                        <strong>{summary.duration_minutes} min</strong>
                      </div>
                      <div>
                        No Travel: <strong>{summary.no_travel_miles} mi</strong> · Severe:{" "}
                        <strong>{summary.severe_miles} mi</strong> · High:{" "}
                        <strong>{summary.high_miles} mi</strong>
                      </div>
                      <div>
                        Avg Risk: <strong>{summary.avg_risk_label}</strong> (
                        {summary.avg_risk})
                      </div>
                    </div>
                  </div>
                );
              })}

              {/* Checkpoint Details List */}
              {selectedRoute && (
                <div className="pt-3">
                  <div className="text-xs font-semibold text-gray-400 uppercase tracking-wider mb-2">
                    {selectedRoute.name} Checkpoints ({selectedRoute.checkpoints.length})
                  </div>
                  <div className="max-h-48 overflow-y-auto border border-gray-800 rounded-lg divide-y divide-gray-800 bg-[#191e29]">
                    {selectedRoute.checkpoints.map((cp, idx) => (
                      <div
                        key={idx}
                        onClick={() => setSelectedCheckpoint(cp)}
                        className="px-3 py-2 text-xs flex items-center justify-between hover:bg-[#222938] cursor-pointer"
                      >
                        <div>
                          <div className="font-semibold text-gray-200">
                            Mile {cp.mile} · {cp.risk_level}
                          </div>
                          <div className="text-[11px] text-gray-400">
                            {new Date(cp.eta).toLocaleTimeString([], {
                              hour: "2-digit",
                              minute: "2-digit",
                            })}{" "}
                            · Wind {cp.wind_mph} mph · Rain {cp.rain_in_hr}" · Snow {cp.snow_in_hr}"
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="pt-4 mt-4 border-t border-gray-800 text-[11px] text-gray-500 leading-snug">
          Routes © Mapbox / OSRM · Map © MapLibre / OpenFreeMap · Geocoding: Nominatim · Weather:{" "}
          <span className="text-blue-400">Open-Meteo.com</span>
        </div>
      </div>

      {/* Right Full-Bleed MapLibre Map */}
      <div className="flex-1 h-full">
        <RouteMap
          routes={routes}
          selectedRouteId={selectedRouteId}
          onSelectRoute={(id) => {
            setSelectedRouteId(id);
            setSelectedCheckpoint(null);
          }}
          heatmapFrames={heatmapFrames}
          isSimulated={isSimulated}
          selectedCheckpoint={selectedCheckpoint}
          onSelectCheckpoint={setSelectedCheckpoint}
          originCoords={originCoords}
          destinationCoords={destinationCoords}
          pinTarget={pinTarget}
          onMapClickPin={handleMapClickPin}
          onDragOriginPin={handleSetOriginPin}
          onDragDestinationPin={handleSetDestinationPin}
        />
      </div>
    </div>
  );
}