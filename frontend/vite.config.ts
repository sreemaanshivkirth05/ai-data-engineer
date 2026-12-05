import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "node:path";

const backend = process.env.VITE_BACKEND_ORIGIN || "http://localhost:8000";
const proxied = ["/api", "/analyze", "/download-cleaned-dataset", "/download-analysis-report",
  "/download-architecture-report", "/outputs", "/static"];

export default defineConfig({
  base: "/studio/",
  plugins: [react()],
  resolve: { alias: { "@": path.resolve(__dirname, "./src") } },
  build: {
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        manualChunks: { react: ["react", "react-dom", "react-router-dom", "@tanstack/react-query"] }
      }
    }
  },
  server: {
    port: 5173,
    proxy: Object.fromEntries(proxied.map(p => [p, { target: backend, changeOrigin: true }]))
  }
});
