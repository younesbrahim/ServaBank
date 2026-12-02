import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const versionFile = fileURLToPath(new URL('../VERSION', import.meta.url));
const appVersion = readFileSync(versionFile, 'utf8').trim();
if (!appVersion) throw new Error(`BankServices VERSION is empty: ${versionFile}`);

export default defineConfig({
  plugins: [react()],
  define: { __BANKSERVICES_VERSION__: JSON.stringify(appVersion) },
  base: '/',
  server: {
    port: 5173,
    host: '127.0.0.1',
    proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true } },
  },
  build: { outDir: '../app/static/react', emptyOutDir: true, assetsDir: 'assets' },
});
