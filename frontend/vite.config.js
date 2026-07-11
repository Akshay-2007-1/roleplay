import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Builds directly into ../static, which engine/api.py already serves as-is:
// GET / -> FileResponse(static/index.html), GET /static/* -> StaticFiles mount.
// base: '/static/' makes every built asset URL absolute under that mount, so
// api.py needs zero changes to serve the new build.
export default defineConfig({
  plugins: [react()],
  base: '/static/',
  build: {
    outDir: '../static',
    emptyOutDir: true,
  },
  server: {
    proxy: {
      // Dev-server convenience: `npm run dev` proxies API calls to the real
      // backend (uvicorn engine.api:app --reload) instead of needing a build
      // for every change.
      '/chat': 'http://127.0.0.1:8000',
      '/state': 'http://127.0.0.1:8000',
      '/cost': 'http://127.0.0.1:8000',
      '/session-info': 'http://127.0.0.1:8000',
      '/session': 'http://127.0.0.1:8000',
      '/history': 'http://127.0.0.1:8000',
      '/start-text': 'http://127.0.0.1:8000',
      '/projects': 'http://127.0.0.1:8000',
    },
  },
});
