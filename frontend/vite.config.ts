import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    allowedHosts: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/uploads': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/assets/brand': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/assets/products': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
});
