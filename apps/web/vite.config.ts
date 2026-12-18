import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { loadEnv, type Plugin } from 'vite'
import { resolve } from 'node:path'

export const buildEndpoint = (value: string | undefined, fallback: string): string =>
  value ?? fallback

export const buildEndpoints = (env: Record<string, string | undefined>) => {
  const host = env.API_HOST ?? '127.0.0.1'
  const port = env.API_PORT ?? '8000'
  const urlHost = host.includes(':') && !host.startsWith('[') ? `[${host}]` : host
  return {
    apiBaseUrl: buildEndpoint(env.VITE_API_BASE_URL, `http://${urlHost}:${port}`),
    webSocketUrl: buildEndpoint(env.VITE_WS_URL, `ws://${urlHost}:${port}/ws/events`)
  }
}

const runtimeMetadata = ({ apiBaseUrl, webSocketUrl }: ReturnType<typeof buildEndpoints>): Plugin => {
  return {
    name: 'jarvis-runtime-metadata',
    generateBundle() {
      this.emitFile({
        type: 'asset',
        fileName: 'runtime-supervisor.json',
        source: `${JSON.stringify({ schemaVersion: 1, apiBaseUrl, webSocketUrl }, null, 2)}\n`
      })
    }
  }
}

export const runtimeBuildConfig = (mode: string, webDirectory = process.cwd()) => {
  const hostedResources = mode === 'resources-hosted'
  const showcase = hostedResources || mode === 'showcase' || process.env.VERCEL_ENV === 'preview'
  const endpoints = showcase ? { apiBaseUrl: '/preview-disabled', webSocketUrl: '' } : buildEndpoints({
    ...loadEnv(mode, resolve(webDirectory, '../..'), ''),
    ...loadEnv(mode, resolve(webDirectory, '../api'), ''),
    ...loadEnv(mode, webDirectory, '')
  })
  return {
    plugins: [react(), runtimeMetadata(endpoints)],
    define: {
      'import.meta.env.VITE_RESOURCES_HOSTED': JSON.stringify(hostedResources ? '1' : ''),
      'import.meta.env.VITE_SHOWCASE': JSON.stringify(showcase ? '1' : ''),
      'import.meta.env.VITE_API_BASE_URL': JSON.stringify(endpoints.apiBaseUrl),
      'import.meta.env.VITE_WS_URL': JSON.stringify(endpoints.webSocketUrl)
    }
  }
}

export default defineConfig(({ mode }) => {
  return {
    ...runtimeBuildConfig(mode),
    build: { rollupOptions: { input: { main: resolve(process.cwd(), "index.html"), ...((mode === 'showcase' || mode === 'resources-hosted' || process.env.VERCEL_ENV === 'preview') ? {} : { remote: resolve(process.cwd(), "remote.html") }) } } },
    server: { port: 5173 },
    test: { environment: 'jsdom', setupFiles: './tests/setup.ts', globals: true, css: true }
  }
})
