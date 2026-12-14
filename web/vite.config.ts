import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 生产环境与后端同源。仅当开发时显式设置 KAW_API_TARGET（如 http://127.0.0.1:8000）才启用本地代理。
const target = process.env.KAW_API_TARGET

export default defineConfig({
  plugins: [vue()],
  server: target ? { proxy: { '/api': { target, changeOrigin: false } } } : undefined,
  build: { target: 'es2022', sourcemap: false },
})
