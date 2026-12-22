import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';

export default defineConfig({
  plugins: [react()],
  build: {
    target: 'esnext',
    outDir: path.resolve(__dirname, '../src/portfoliolab/static'),
    emptyOutDir: true,
  },
  server: {
    port: 5173,
    proxy: {
      // Keep the browser's Host so the API's same-origin check passes in development
      '/api': { target: 'http://127.0.0.1:8765', changeOrigin: false },
      '/bridge.py': { target: 'http://127.0.0.1:8765', changeOrigin: false },
    },
  },
});
