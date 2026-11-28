import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

export default defineConfig(({ mode }) => ({
  base: `/oral-sp/${mode === 'teacher' ? 'teacher' : 'student'}/`,
  plugins: [react()],
  server: {
    proxy: {
      '/oral-sp/api': {
        target: 'http://localhost:8000',
        rewrite: (path) => path.replace(/^\/oral-sp\/api/, '/api'),
      },
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: './src/test/setup.ts',
  },
}))
