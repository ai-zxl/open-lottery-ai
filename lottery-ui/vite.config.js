import {defineConfig} from 'vite'
import vue from '@vitejs/plugin-vue'
import {fileURLToPath, URL} from 'node:url' // 👈 新增

// Vite 配置
export default defineConfig({
  plugins: [vue()],
  resolve: {                                      // 👈 新增这个对象
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url))
    }
  },
  server: {
    host: true,      // 同时监听 IPv4/IPv6，避免 127.0.0.1:8888 被拒
    port: 8888,
    proxy: {
      '/api': {
        target: 'http://localhost:8010',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      }
    }
  }
})