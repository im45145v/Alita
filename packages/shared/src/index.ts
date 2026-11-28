export interface HealthResponse {
  status: "ok";
  database?: "available" | null;
}
