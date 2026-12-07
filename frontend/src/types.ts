export type RiskLevel = "Low" | "Moderate" | "High" | "Severe" | "No Travel" | "Unknown";

export interface Checkpoint {
  mile: number;
  lat: number;
  lon: number;
  eta: string;
  wind_mph: number;
  rain_in_hr: number;
  snow_in_hr: number;
  risk_score: number;
  risk_level: RiskLevel;
}

export interface RouteSummary {
  total_miles: number;
  duration_minutes: number;
  no_travel_miles: number;
  severe_miles: number;
  high_miles: number;
  avg_risk: number;
  avg_risk_label: RiskLevel;
}

export interface TruckRoute {
  id: string;
  name: string;
  rank: number;
  recommended: boolean;
  geometry: [number, number][]; // [lat, lon] from Django backend
  duration_sec: number;
  checkpoints: Checkpoint[];
  summary: RouteSummary;
}

export interface RouteAnalysisResponse {
  simulated: boolean;
  routes: TruckRoute[];
  heatmap_frames: Record<string, [number, number, number][]>; // [lat, lon, intensity]
}