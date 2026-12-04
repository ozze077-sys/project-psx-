import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// `npm run dev`   -> http://localhost:5173 (hot reload), API calls are proxied to the Python backend on :8000
// `npm run build` -> web/react (already served by the running backend under /static) - no server restart needed;
//                    the page itself is copied to frontend/dist/index.html, which the backend serves at "/".
export default defineConfig(({ command }) => ({
  base: command === "build" ? "/static/react/" : "/",
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": { target: "http://127.0.0.1:8000", changeOrigin: true } },
  },
  build: { outDir: "../web/react", emptyOutDir: true, chunkSizeWarningLimit: 900 },
}));
