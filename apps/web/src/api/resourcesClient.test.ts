import { afterEach, expect, it, vi } from 'vitest'
import { request } from './client'
import { setResourcesToken } from './resourcesSession'

vi.mock('./resourcesSession', () => {
  let token = ''
  return {
    hostedResources: true,
    getResourcesToken: () => token,
    setResourcesToken: (value: string) => { token = value },
  }
})

afterEach(() => {
  setResourcesToken('')
  vi.unstubAllGlobals()
})

it('sends hosted Resources requests to the same origin without a caller-selected identity', async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ data: [] })))
  vi.stubGlobal('fetch', fetch)
  setResourcesToken('fixture-operator-token')
  await request('/api/model-configuration/benchmarks/groq-smoke', { headers: { 'X-Jarvis-Actor-Id': 'ignored' } })
  expect(fetch).toHaveBeenCalledExactlyOnceWith('/api/resources/model-configuration/benchmarks/groq-smoke', {
    cache: 'no-store',
    redirect: 'error',
    credentials: 'omit',
    headers: {
      'Content-Type': 'application/json',
      Authorization: 'Bearer fixture-operator-token',
    },
  })
})
