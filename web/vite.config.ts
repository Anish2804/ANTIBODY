import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// Relative base: the same build works at a domain root, under a sub-path and behind the API.
export default defineConfig({
  base: "./",
  plugins: [react()],
  worker: { format: "es" },
  server: { port: 5300, proxy: { "/v1": "http://127.0.0.1:8300" } },
  preview: { port: 5301, strictPort: true },
});
