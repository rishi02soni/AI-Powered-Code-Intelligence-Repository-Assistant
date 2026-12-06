import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

const proxy = {
  "/api": {
    target: process.env.CODEATLAS_API_URL ?? "http://127.0.0.1:8100",
    changeOrigin: true,
  },
};

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 3000, proxy, allowedHosts: [".preview.chatgpt.site"] },
  preview: { port: 3000, proxy, allowedHosts: [".preview.chatgpt.site"] },
});
