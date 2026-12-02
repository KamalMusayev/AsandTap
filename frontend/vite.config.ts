import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The browser only talks to this dev server; /api is proxied to the local backend.
// API keys stay on the backend (never in the bundle).
const BACKEND = process.env.ASANDTAP_BACKEND ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": { target: BACKEND, changeOrigin: false, timeout: 180000, proxyTimeout: 180000 } } },
  preview: { proxy: { "/api": { target: BACKEND, timeout: 180000, proxyTimeout: 180000 } } },
  build: { chunkSizeWarningLimit: 1500 },
});
