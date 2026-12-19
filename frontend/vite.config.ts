/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Development: the API runs on :8000 (uvicorn) and the UI on :5173. Requests to /api go through the dev
// server, so the browser sees one origin and the SameSite=Strict session cookie works as in production.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8000" } },
  test: { environment: "jsdom", setupFiles: ["./src/test/setup.ts"], css: false },
});
