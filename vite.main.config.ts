import { defineConfig } from 'vite';

// https://vitejs.dev/config
// original-fs (#9100 src/main/update.ts): Electron's own module, not a package to bundle.
export default defineConfig({ build: { rollupOptions: { external: ['original-fs'] } } });
