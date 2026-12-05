import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// 产物直接放进 Python 包内，由 FastAPI 的 StaticFiles 托管。
// base 用相对路径，服务挂在 /music/ 等子路径下也能正常加载资源。
export default defineConfig({
  plugins: [vue()],
  base: './',
  build: {
    // 产物先落在 web/dist，镜像构建阶段再复制进 Python 包。
    outDir: 'dist',
    emptyOutDir: true,
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8080',
    },
  },
})
