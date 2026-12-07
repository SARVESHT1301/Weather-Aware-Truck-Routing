import React, { useEffect, useMemo, useRef, useState } from "react";
import Map, {
  Source,
  Layer,
  Marker,
  Popup,
  NavigationControl,
  MapRef,
} from "react-map-gl/maplibre";
import maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { Checkpoint, RiskLevel, TruckRoute } from "./types";

const RISK_COLORS: Record<RiskLevel, string> = {
  Low: "#22c55e",
  Moderate: "#eab308",
  High: "#f97316",
  Severe: "#ef4444",
  "No Travel": "#a855f7",
  Unknown: "#9ca3af",
};

interface LatLon {
  lat: number;
  lon: number;
}

interface RouteMapProps {
  routes: TruckRoute[];
  selectedRouteId: string | null;
  onSelectRoute: (id: string) => void;
  heatmapFrames: Record<string, [number, number, number][]> | null;
  isSimulated: boolean;
  selectedCheckpoint: Checkpoint | null;
  onSelectCheckpoint: (cp: Checkpoint | null) => void;
  originCoords: LatLon | null;
  destinationCoords: LatLon | null;
  pinTarget: "origin" | "destination";
  onMapClickPin: (coords: LatLon) => void;
  onDragOriginPin: (coords: LatLon) => void;
  onDragDestinationPin: (coords: LatLon) => void;
}

export default function RouteMap({
  routes,
  selectedRouteId,
  onSelectRoute,
  heatmapFrames,
  isSimulated,
  selectedCheckpoint,
  onSelectCheckpoint,
  originCoords,
  destinationCoords,
  pinTarget,
  onMapClickPin,
  onDragOriginPin,
  onDragDestinationPin,
}: RouteMapProps) {
  const mapRef = useRef<MapRef>(null);
  const [forecastHour, setForecastHour] = useState<number>(0);

  useEffect(() => {
    if (!routes.length || !mapRef.current) return;
    const bounds = new maplibregl.LngLatBounds();
    routes.forEach((r) =>
      r.geometry.forEach(([lat, lon]) => bounds.extend([lon, lat]))
    );
    if (!bounds.isEmpty()) {
      mapRef.current.fitBounds(bounds, { padding: 60, duration: 700 });
    }
  }, [routes]);

  const heatmapGeoJson = useMemo(() => {
    const pts = heatmapFrames?.[String(forecastHour)] ?? [];
    return {
      type: "FeatureCollection" as const,
      features: pts.map(([lat, lon, intensity]) => ({
        type: "Feature" as const,
        properties: { intensity },
        geometry: { type: "Point" as const, coordinates: [lon, lat] },
      })),
    };
  }, [heatmapFrames, forecastHour]);

  const activeRoute = routes.find((r) => r.id === selectedRouteId) ?? routes[0];
  const routeGeoJson = useMemo(
    () =>
      routes.map((route) => ({
        id: route.id,
        data: {
          type: "Feature" as const,
          properties: { routeId: route.id },
          geometry: {
            type: "LineString" as const,
            coordinates: route.geometry.map(([lat, lon]) => [lon, lat]),
          },
        },
      })),
    [routes]
  );

  const startPin: LatLon | null = activeRoute?.geometry?.length
    ? { lat: activeRoute.geometry[0][0], lon: activeRoute.geometry[0][1] }
    : originCoords;

  const endPin: LatLon | null = activeRoute?.geometry?.length
    ? {
        lat: activeRoute.geometry[activeRoute.geometry.length - 1][0],
        lon: activeRoute.geometry[activeRoute.geometry.length - 1][1],
      }
    : destinationCoords;

  return (
    <div className="relative h-full w-full">
      {/* Top-Center Instruction / Simulation Banner */}
      {routes.length === 0 ? (
        <div className="absolute top-4 left-1/2 -translate-x-1/2 z-10 bg-[#161b24]/95 text-gray-200 text-xs font-medium px-4 py-2 rounded-full shadow-lg border border-gray-700">
          Click map to place{" "}
          <span className={pinTarget === "origin" ? "text-emerald-400 font-bold" : "text-red-400 font-bold"}>
            {pinTarget === "origin" ? "Origin" : "Destination"}
          </span>{" "}
          pin (or drag pins), then click &quot;Compare routes&quot;.
        </div>
      ) : (
        isSimulated && (
          <div className="absolute top-4 left-1/2 -translate-x-1/2 z-10 bg-amber-600/95 text-white text-xs font-semibold px-4 py-1.5 rounded-full shadow-lg">
            SIMULATED STORM DEMO ACTIVE
          </div>
        )
      )}

      {/* Top-Right 0-48h Weather Heatmap Slider */}
      {heatmapFrames && (
        <div className="absolute top-4 right-14 z-10 bg-[#161b24]/95 text-gray-100 p-3.5 rounded-xl shadow-lg border border-gray-700 w-64">
          <div className="flex justify-between text-xs font-semibold mb-1.5">
            <span>Corridor Weather Heatmap</span>
            <span className="text-blue-400 font-mono">+{forecastHour}h</span>
          </div>
          <input
            type="range"
            min={0}
            max={48}
            value={forecastHour}
            onChange={(e) => setForecastHour(Number(e.target.value))}
            className="w-full accent-blue-500 cursor-pointer"
          />
          <div className="flex justify-between text-[10px] text-gray-400 mt-1">
            <span>0h</span>
            <span>24h</span>
            <span>48h</span>
          </div>
        </div>
      )}

      {/* Bottom-Left Risk Legend */}
      <div className="absolute bottom-6 left-4 z-10 bg-[#161b24]/95 text-gray-200 px-3.5 py-2.5 rounded-xl shadow-lg border border-gray-700 text-xs space-y-1.5">
        {(Object.keys(RISK_COLORS) as RiskLevel[]).map((label) => (
          <div key={label} className="flex items-center gap-2">
            <span
              className="inline-block w-2.5 h-2.5 rounded-full"
              style={{ backgroundColor: RISK_COLORS[label] }}
            />
            <span>{label}</span>
          </div>
        ))}
      </div>

      <Map
        ref={mapRef}
        initialViewState={{ longitude: -98.5795, latitude: 39.8283, zoom: 3.8 }}
        style={{ width: "100%", height: "100%" }}
        mapStyle="https://tiles.openfreemap.org/styles/liberty"
        interactiveLayerIds={routes.map((r) => `line-${r.id}`)}
        onClick={(e) => {
          const clickedRouteId = e.features?.[0]?.properties?.routeId;
          if (clickedRouteId) {
            onSelectRoute(clickedRouteId);
            return;
          }
          onMapClickPin({ lat: e.lngLat.lat, lon: e.lngLat.lng });
        }}
      >
        <NavigationControl position="top-right" />

        {/* Corridor Weather Heatmap */}
        {heatmapFrames && (
          <Source id="weather-heatmap" type="geojson" data={heatmapGeoJson}>
            <Layer
              id="weather-heatmap-layer"
              type="heatmap"
              paint={{
                "heatmap-weight": ["get", "intensity"],
                "heatmap-intensity": 1.2,
                "heatmap-radius": 45,
                "heatmap-opacity": 0.65,
                "heatmap-color": [
                  "interpolate",
                  ["linear"],
                  ["heatmap-density"],
                  0,
                  "rgba(34,197,94,0)",
                  0.2,
                  "#22c55e",
                  0.4,
                  "#eab308",
                  0.6,
                  "#f97316",
                  0.8,
                  "#ef4444",
                  1.0,
                  "#a855f7",
                ],
              }}
            />
          </Source>
        )}

        {/* 3 Route Polylines */}
        {routeGeoJson.map(({ id, data }) => {
          const isSelected = id === activeRoute?.id;
          return (
            <Source
              key={id}
              id={`source-${id}`}
              type="geojson"
              data={data}
            >
              <Layer
                id={`line-${id}`}
                type="line"
                layout={{ "line-join": "round", "line-cap": "round" }}
                paint={{
                  "line-color": isSelected ? "#2563eb" : "#64748b",
                  "line-width": isSelected ? 6 : 4,
                  "line-opacity": isSelected ? 0.95 : 0.6,
                }}
              />
            </Source>
          );
        })}

        {/* Draggable Origin Pin (Green Location Pin) */}
        {startPin && (
          <Marker
            longitude={startPin.lon}
            latitude={startPin.lat}
            anchor="bottom"
            draggable
            onDragEnd={(e) =>
              onDragOriginPin({ lat: e.lngLat.lat, lon: e.lngLat.lng })
            }
          >
            <div title="Origin (Drag to move)" className="flex flex-col items-center cursor-grab">
              <span className="bg-emerald-600 text-white text-[10px] font-bold px-1.5 py-0.5 rounded shadow mb-0.5">
                ORIGIN
              </span>
              <svg className="w-7 h-7 text-emerald-600 drop-shadow" viewBox="0 0 24 24" fill="currentColor">
                <path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5a2.5 2.5 0 110-5 2.5 2.5 0 010 5z" />
              </svg>
            </div>
          </Marker>
        )}

        {/* Draggable Destination Pin (Red Location Pin) */}
        {endPin && (
          <Marker
            longitude={endPin.lon}
            latitude={endPin.lat}
            anchor="bottom"
            draggable
            onDragEnd={(e) =>
              onDragDestinationPin({ lat: e.lngLat.lat, lon: e.lngLat.lng })
            }
          >
            <div title="Destination (Drag to move)" className="flex flex-col items-center cursor-grab">
              <span className="bg-red-600 text-white text-[10px] font-bold px-1.5 py-0.5 rounded shadow mb-0.5">
                DEST
              </span>
              <svg className="w-8 h-8 text-red-600 drop-shadow" viewBox="0 0 24 24" fill="currentColor">
                <path d="M12 2C8.13 2 5 5.13 5 9c0 5.25 7 13 7 13s7-7.75 7-13c0-3.87-3.13-7-7-7zm0 9.5a2.5 2.5 0 110-5 2.5 2.5 0 010 5z" />
              </svg>
            </div>
          </Marker>
        )}

        {/* Weather Risk Checkpoints */}
        {routes.flatMap((route) => {
          const isSelected = route.id === activeRoute?.id;
          return route.checkpoints.map((cp, idx) => (
            <Marker
              key={`${route.id}-${idx}`}
              longitude={cp.lon}
              latitude={cp.lat}
              anchor="center"
              onClick={(e) => {
                e.originalEvent.stopPropagation();
                onSelectRoute(route.id);
                onSelectCheckpoint(cp);
              }}
            >
              <span
                title={`${route.name} — Mile ${cp.mile} (${cp.risk_level})`}
                className={`block rounded-full border-2 border-white shadow cursor-pointer ${
                  isSelected ? "w-3.5 h-3.5 ring-2 ring-blue-400" : "w-2.5 h-2.5"
                }`}
                style={{
                  backgroundColor: RISK_COLORS[cp.risk_level],
                  opacity: isSelected ? 1 : 0.55,
                }}
              />
            </Marker>
          ));
        })}

        {/* Checkpoint Detail Popup */}
        {selectedCheckpoint && (
          <Popup
            longitude={selectedCheckpoint.lon}
            latitude={selectedCheckpoint.lat}
            anchor="bottom"
            onClose={() => onSelectCheckpoint(null)}
            closeOnClick={false}
          >
            <p className="text-xs text-gray-900 m-0 leading-relaxed">
              <strong>
                Mile {selectedCheckpoint.mile} — {selectedCheckpoint.risk_level}
              </strong>
              <br />
              ETA: {new Date(selectedCheckpoint.eta).toLocaleString()}
              <br />
              Wind: {selectedCheckpoint.wind_mph} mph | Rain:{" "}
              {selectedCheckpoint.rain_in_hr} in/hr | Snow:{" "}
              {selectedCheckpoint.snow_in_hr} in/hr
            </p>
          </Popup>
        )}
      </Map>
    </div>
  );
}