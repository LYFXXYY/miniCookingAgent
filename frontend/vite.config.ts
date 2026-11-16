import { defineConfig, loadEnv } from 'vite';
import vue from '@vitejs/plugin-vue';
import { resolve } from 'path';

const PROXY_ROUTES = ['/auth', '/chat', '/sessions', '/documents', '/retrieval', '/comparisons'];

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, resolve(__dirname, '..'), '');
  const backendTarget = env.VITE_API_TARGET || `http://127.0.0.1:${env.PORT || '8000'}`;
  const proxy: Record<string, string | { target: string; ws: boolean }> = {};
  for (const route of PROXY_ROUTES) {
    proxy[route] = backendTarget;
  }
  proxy['/asr'] = { target: backendTarget.replace(/^http/, 'ws'), ws: true };
  console.log(`[vite] API 代理目标: ${backendTarget}（ASR: ${proxy['/asr'].target}）`);

  return {
    plugins: [
      {
        name: 'serve-root-index',
        configureServer(server) {
          server.middlewares.use((req, _res, next) => {
            if (req.url === '/') {
              req.url = '/index.html';
            }
            next();
          });
        },
      },
      vue(),
    ],
    resolve: {
      alias: {
        '@': resolve(__dirname, './src'),
      },
    },
    build: {
      outDir: 'dist',
      emptyOutDir: true,
      rollupOptions: {
        output: {
          entryFileNames: 'assets/[name]-[hash].js',
          chunkFileNames: 'assets/[name]-[hash].js',
          assetFileNames: 'assets/[name]-[hash].[ext]',
        },
      },
    },
    server: {
      host: '0.0.0.0',
      port: Number(env.FRONTEND_PORT) || 5173,
      proxy,
    },
  };
});
