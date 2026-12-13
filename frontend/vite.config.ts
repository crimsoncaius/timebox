/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv, type Plugin } from 'vite'

function hostedAccounts(mode: string, env: Record<string, string>): Plugin {
  if (mode !== 'multi-user') throw new Error('Use npm run build:accounts on Vercel')
  if (!/^https:\/\/[a-z0-9.-]+$/.test(env.VITE_API_BASE_URL ?? '') ||
      !/^https:\/\/[a-z0-9]{20}\.supabase\.co$/.test(env.VITE_SUPABASE_URL ?? '') ||
      !/^sb_publishable_[A-Za-z0-9_-]+$/.test(env.VITE_SUPABASE_PUBLISHABLE_KEY ?? '')) {
    throw new Error('Set the HTTPS API and Supabase origins and Supabase publishable key for this deployment')
  }
  const fingerprint = process.env.TIMEBOX_ANDROID_CERT_SHA256?.toUpperCase()
  const packageName = process.env.TIMEBOX_ANDROID_PACKAGE
  if (!fingerprint || !/^([0-9A-F]{2}:){31}[0-9A-F]{2}$/.test(fingerprint) ||
      (packageName !== 'com.timebox.android' && packageName !== 'com.timebox.android.issue353')) {
    throw new Error('Set TIMEBOX_ANDROID_PACKAGE and the colon-separated TIMEBOX_ANDROID_CERT_SHA256')
  }
  return {
    name: 'timebox-app-links',
    generateBundle() {
      this.emitFile({
        type: 'asset', fileName: '.well-known/assetlinks.json',
        source: JSON.stringify([{
          relation: ['delegate_permission/common.handle_all_urls'],
          target: { namespace: 'android_app', package_name: packageName, sha256_cert_fingerprints: [fingerprint] },
        }]),
      })
    },
  }
}

// https://vite.dev/config/
export default defineConfig(({ mode, command }) => {
  const env = loadEnv(mode, process.cwd(), 'VITE_')
  const defaultProxyTarget = mode === 'review' ? 'http://127.0.0.1:8001' : 'http://127.0.0.1:8000'

  return {
    plugins: [react(), tailwindcss(), command === 'build' && process.env.VERCEL === '1' && hostedAccounts(mode, env)],
    server: {
      port: 5174,
      strictPort: true,
      proxy: {
        '/api': {
          target: env.VITE_API_PROXY_TARGET || defaultProxyTarget,
          changeOrigin: true,
          rewrite: (path: string) => path.replace(/^\/api/, ''),
        },
      },
    },
    test: {
      globals: true,
      environment: 'jsdom',
      setupFiles: './src/test/setup.ts',
      exclude: ['**/node_modules/**', '**/e2e/**', '**/dist/**'],
    },
  }
})
