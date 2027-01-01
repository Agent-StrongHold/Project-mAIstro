import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1", // DevSkim: ignore DS162092 until 2027-12-31 — local preview bind, not a production endpoint
    port: 5180,
  },
  preview: {
    host: "127.0.0.1", // DevSkim: ignore DS162092 until 2027-12-31 — local preview bind, not a production endpoint
    port: 5180,
  },
  test: {
    environment: "jsdom",
    globals: true,
    css: true,
  },
});
