// Runtime validation coverage for all-route checkpoint selection.
// @vitest-environment jsdom
import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import RouteMap from "../src/RouteMap";
import { TruckRoute } from "../src/types";

vi.mock("react-map-gl/maplibre", async () => {
  const ReactModule = await import("react");
  const Map = ReactModule.forwardRef<
    HTMLDivElement,
    React.PropsWithChildren<Record<string, unknown>>
  >((props, ref) => ReactModule.createElement("div", { ref }, props.children));

  return {
    default: Map,
    Source: ({ children }: React.PropsWithChildren) =>
      ReactModule.createElement(ReactModule.Fragment, null, children),
    Layer: () => null,
    Marker: ({
      children,
      onClick,
    }: React.PropsWithChildren<{ onClick?: (event: unknown) => void }>) =>
      ReactModule.createElement(
        "div",
        {
          onClick: () =>
            onClick?.({ originalEvent: { stopPropagation: () => undefined } }),
        },
        children
      ),
    Popup: ({ children }: React.PropsWithChildren) =>
      ReactModule.createElement("div", null, children),
    NavigationControl: () => null,
  };
});

vi.mock("maplibre-gl", () => ({
  default: {
    LngLatBounds: class {
      extend() { return this; }
      isEmpty() { return true; }
    },
  },
}));

const checkpoint = (mile: number, risk_level: "Low" | "Severe") => ({
  mile,
  lat: 30 + mile / 100,
  lon: -95 + mile / 100,
  eta: "2026-01-01T12:00:00Z",
  wind_mph: 20,
  rain_in_hr: 0,
  snow_in_hr: 0,
  risk_score: risk_level === "Severe" ? 4 : 1,
  risk_level,
});

const routes: TruckRoute[] = [
  {
    id: "route-1",
    name: "Route 1",
    rank: 1,
    recommended: true,
    geometry: [[30, -95], [31, -94]],
    duration_sec: 3600,
    checkpoints: [checkpoint(0, "Low")],
    summary: {
      total_miles: 1,
      duration_minutes: 60,
      no_travel_miles: 0,
      severe_miles: 0,
      high_miles: 0,
      avg_risk: 1,
      avg_risk_label: "Low",
    },
  },
  {
    id: "route-2",
    name: "Route 2",
    rank: 2,
    recommended: false,
    geometry: [[30, -95], [31, -94]],
    duration_sec: 3600,
    checkpoints: [checkpoint(2, "Severe")],
    summary: {
      total_miles: 1,
      duration_minutes: 60,
      no_travel_miles: 0,
      severe_miles: 1,
      high_miles: 0,
      avg_risk: 4,
      avg_risk_label: "Severe",
    },
  },
  {
    id: "route-3",
    name: "Route 3",
    rank: 3,
    recommended: false,
    geometry: [[30, -95], [31, -94]],
    duration_sec: 3600,
    checkpoints: [checkpoint(3, "Low")],
    summary: {
      total_miles: 1,
      duration_minutes: 60,
      no_travel_miles: 0,
      severe_miles: 0,
      high_miles: 0,
      avg_risk: 1,
      avg_risk_label: "Low",
    },
  },
];

describe("RouteMap checkpoint selection", () => {
  it("shows all routes' checkpoints and selects a route from any checkpoint", () => {
    const onSelectRoute = vi.fn();
    const onSelectCheckpoint = vi.fn();
    const props = {
      routes,
      selectedRouteId: "route-1",
      onSelectRoute,
      heatmapFrames: null,
      isSimulated: false,
      selectedCheckpoint: null,
      onSelectCheckpoint,
      originCoords: null,
      destinationCoords: null,
      pinTarget: "origin" as const,
      onMapClickPin: vi.fn(),
      onDragOriginPin: vi.fn(),
      onDragDestinationPin: vi.fn(),
    };
    const { rerender } = render(<RouteMap {...props} />);

    const otherRouteCheckpoint = screen.getByTitle(
      "Route 2 — Mile 2 (Severe)"
    );
    expect(screen.getByTitle("Route 1 — Mile 0 (Low)")).toBeTruthy();
    expect(screen.getByTitle("Route 3 — Mile 3 (Low)")).toBeTruthy();

    fireEvent.click(otherRouteCheckpoint);

    expect(onSelectRoute).toHaveBeenCalledWith("route-2");
    expect(onSelectCheckpoint).toHaveBeenCalledWith(routes[1].checkpoints[0]);
    rerender(
      <RouteMap
        {...props}
        selectedRouteId="route-2"
        selectedCheckpoint={routes[1].checkpoints[0]}
      />
    );
    expect(screen.getByText(/Mile 2 — Severe/)).toBeTruthy();
  });
});
