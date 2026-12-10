import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

// Served by the FastAPI app at /app/ in production; in `npm run dev` API calls are proxied to it.
const API = process.env.CRISISFORGE_API_URL ?? "http://127.0.0.1:8731";
const proxied = ["/plans", "/map", "/health"];

export default defineConfig({
  base: "/app/",
  plugins: [react()],
  server: { port: 5173, strictPort: true, proxy: Object.fromEntries(proxied.map((p) => [p, API])) },
  test: { environment: "node" },
});
