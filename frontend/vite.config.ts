import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In development `npm run dev` serves on 5173 and forwards /api to the API container.
export default defineConfig({
  plugins: [react()],
  // plotly.js-dist-min alone is about 4.6 MB minified; it is its own chunk, loaded with the first chart.
  build: { chunkSizeWarningLimit: 6000 },
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:8000" },
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
  },
});
