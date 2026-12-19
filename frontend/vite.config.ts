import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { VitePWA } from "vite-plugin-pwa";

const BACKEND = "http://localhost:8000";

export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      injectRegister: "auto",
      includeAssets: ["icon.svg"],
      manifest: {
        name: "StepBound",
        short_name: "StepBound",
        description:
          "Walk to earn coins, charge loot crates and fight bosses. Steps-only, privacy-first.",
        theme_color: "#1c1a27",
        background_color: "#12111a",
        display: "standalone",
        start_url: "/",
        scope: "/",
        icons: [
          { src: "icon.svg", sizes: "any", type: "image/svg+xml", purpose: "any" },
          { src: "icon.svg", sizes: "any", type: "image/svg+xml", purpose: "maskable" },
        ],
      },
      workbox: {
        // Never serve API calls (or the OAuth redirect flow) from the SW cache.
        navigateFallbackDenylist: [/^\/api\//],
        globPatterns: ["**/*.{js,css,html,svg}"],
      },
    }),
  ],
  server: {
    port: 5173,
    proxy: {
      // Same-origin proxy so the HttpOnly session cookie just works.
      "/api": { target: BACKEND, changeOrigin: false },
    },
  },
  preview: {
    port: 4173,
    proxy: {
      "/api": { target: BACKEND, changeOrigin: false },
    },
  },
});
