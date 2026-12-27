import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

// The backend (Pipecat runner + /api) runs on 7860. In dev, Vite forwards the API and the WebRTC
// signalling (/start, then /sessions/{id}/api/offer) to it, so the app only ever uses relative URLs.
const backend = process.env.PROSPER_BACKEND ?? 'http://localhost:7860'

export default defineConfig({
  plugins: [react()],
  test: { include: ['src/**/*.test.ts'] },
  server: {
    port: 5175,
    strictPort: true,
    // The sample clinic's notes live next to the backend's data.
    fs: { allow: ['.', '../data/clinic-notes'] },
    proxy: {
      '/api': backend,
      '/start': backend,
      '/sessions': backend,
    },
  },
})
