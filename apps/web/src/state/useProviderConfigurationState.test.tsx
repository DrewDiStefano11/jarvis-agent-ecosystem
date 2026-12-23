import { act, renderHook, waitFor } from '@testing-library/react'
import { beforeEach, expect, it, vi } from 'vitest'
import { request } from '../api/client'
import { useProviderConfigurationState, type ProviderConfiguration } from './useProviderConfigurationState'

vi.mock('../api/client', () => ({ request: vi.fn() }))
beforeEach(() => vi.clearAllMocks())

it('does not execute under an old operator after approval resolves', async () => {
  const prepared={id:'acceptance-1',plan_hash:'a'.repeat(64),status:'prepared',plan:{provider_name:'groq',profile_revision:2},initialized_capacity:false}
  let resolveApproval!:(value:unknown)=>void
  vi.mocked(request).mockImplementation(path=>path.endsWith('/approve') ? new Promise(resolve=>{resolveApproval=resolve}) : Promise.resolve(prepared))
  const hook=renderHook(({actor})=>useProviderConfigurationState(actor,vi.fn()),{initialProps:{actor:'operator-a'}})
  await act(async()=>{await hook.result.current.prepareGroqAcceptance({})})
  let pending!:Promise<void>
  act(()=>{pending=hook.result.current.approveAndExecuteGroqAcceptance('acceptance-1','a'.repeat(64)).catch(()=>undefined)})
  hook.rerender({actor:'operator-b'})
  expect(hook.result.current.acceptance).toBeNull()
  await act(async()=>{resolveApproval({...prepared,status:'approved'});await pending})
  expect(vi.mocked(request).mock.calls.some(call=>call[0].endsWith('/execute'))).toBe(false)
})

it('prepares without inference and sends only after a separate explicit approval action', async () => {
  vi.clearAllMocks()
  const prepared = { id: 'acceptance-1', plan_hash: 'a'.repeat(64), status: 'prepared', plan: { provider_name: 'groq', profile_revision: 2 }, initialized_capacity: false }
  const receipt = { id: 'acceptance-1', status: 'succeeded', score: 1 }
  vi.mocked(request).mockImplementation(async path => path.endsWith('/approve') ? { ...prepared, status: 'approved' } : path.endsWith('/execute') ? { ...prepared, status: 'succeeded' } : path.endsWith('/benchmarks/groq-smoke') ? [receipt] : prepared)
  const hook = renderHook(() => useProviderConfigurationState('operator-a', vi.fn()))
  await act(async () => { await hook.result.current.prepareGroqAcceptance({ provider_name: 'groq', expected_revision: 2, account_evidence: {} }) })
  expect(vi.mocked(request).mock.calls.map(call => call[0])).toEqual(['/api/model-configuration/groq/acceptance/prepare'])
  await act(async () => { await hook.result.current.approveAndExecuteGroqAcceptance('acceptance-1', 'a'.repeat(64)) })
  expect(vi.mocked(request).mock.calls.map(call => call[0])).toEqual([
    '/api/model-configuration/groq/acceptance/prepare', '/api/model-configuration/groq/acceptance/acceptance-1/approve', '/api/model-configuration/groq/acceptance/acceptance-1/execute',
    '/api/model-configuration/benchmarks/groq-smoke',
  ])
  expect(vi.mocked(request).mock.calls[1]?.[1]?.body).toBe(JSON.stringify({ expected_plan_hash: 'a'.repeat(64), confirmation: 'approve_exactly_one_groq_request' }))
  expect(hook.result.current.acceptance?.status).toBe('succeeded')
  expect(hook.result.current.benchmarkRuns).toEqual([receipt])
})

it('does not fetch off-page or expose another identity’s saved provider projection', async () => {
  const data: ProviderConfiguration = { integrations: [], profiles: [], execution_mode: 'disabled', cloud_execution_enabled: false, credential_storage: 'windows_dpapi' }
  const pending: Array<(value: ProviderConfiguration) => void> = []
  const history = [{ run_id: 'run-a' }]
  vi.mocked(request).mockImplementation((path, options) => {
    if (path.endsWith('/benchmarks/screening/fixtures')) {
      const headers = new Headers(options?.headers)
      return Promise.resolve(headers.get('X-Jarvis-Actor-Id') === 'operator-a' ? history : [])
    }
    return new Promise(resolve => { pending.push(resolve as (value: ProviderConfiguration) => void) })
  })
  const selectActor = vi.fn()
  const hook = renderHook(({ actor }) => useProviderConfigurationState(actor, selectActor), { initialProps: { actor: 'operator-a' } })
  expect(request).not.toHaveBeenCalled()
  act(() => hook.result.current.setActive(true))
  await waitFor(() => expect(pending).toHaveLength(1))
  await act(async () => { pending[0]!(data) })
  expect(hook.result.current.data).toEqual(data)
  await waitFor(() => expect(hook.result.current.screeningRuns).toEqual(history))
  hook.rerender({ actor: 'operator-b' })
  expect(hook.result.current.data).toBeNull()
  expect(hook.result.current.screeningRuns).toBeNull()
  await waitFor(() => expect(hook.result.current.screeningRuns).toEqual([]))
  await waitFor(() => expect(pending).toHaveLength(2))
  expect(hook.result.current.data).toBeNull()
  hook.unmount()
  await act(async () => { pending[1]!(data) })
})

it('refreshes the first saved provider under the operator selected during setup', async () => {
  const saved = { provider_name: 'groq', revision: 1 }
  let finish!: (profile: typeof saved) => void
  vi.mocked(request).mockImplementation(path => path.endsWith('/test-and-save')
    ? new Promise(resolve => { finish = resolve })
    : Promise.resolve({ profiles: [saved] }))
  const hook = renderHook(({ actor }) => useProviderConfigurationState(actor, vi.fn()), {
    initialProps: { actor: '' },
  })
  let save!: Promise<unknown>
  act(() => {
    save = hook.result.current.onboardProvider({ integration: 'groq', api_key: 'fixture-only' }, 'operator-a')
  })
  hook.rerender({ actor: 'operator-a' })
  await act(async () => { finish(saved); await save })
  expect(hook.result.current.data?.profiles).toEqual([saved])
  expect(vi.mocked(request).mock.calls[1]?.[1]?.headers).toEqual({ 'X-Jarvis-Actor-Id': 'operator-a' })
})


it('prepares a live plan without inference and spends its signed approval once', async () => {
  const profile = { provider_name: 'groq', selected_model: 'sample', revision: 3, enabled: false, credential_configured: true }
  const evidence = { provider_name: 'groq', expected_revision: 3, evidence: {}, paid_ceiling_usd: 0 as const }
  const plan = { run_id: 'run-signed', provider_name: 'groq', model: 'sample', expires_at: new Date(Date.now() + 60_000).toISOString() }
  const approval = { plan, plan_hash: 'reviewed-hash', plan_signature: 'private-signature' }
  vi.mocked(request).mockImplementation(async path => {
    if (path.endsWith('/profiles')) return { profiles: [profile], live_screening_available: true }
    if (path.endsWith('/prepare')) return approval
    if (path.endsWith('/execute')) return { result: { quality_percent: 100 } }
    return []
  })
  const hook = renderHook(() => useProviderConfigurationState('operator-a', vi.fn()))
  await act(async () => { await hook.result.current.refreshProviders() })
  await act(async () => { await hook.result.current.prepareLiveScreening(evidence) })
  expect(hook.result.current.liveScreeningProposal).toEqual({ plan, plan_hash: approval.plan_hash })
  expect(vi.mocked(request).mock.calls.some(([path]) => path.endsWith('/execute'))).toBe(false)
  await act(async () => {
    await expect(hook.result.current.executeLiveScreening('wrong-hash', evidence)).rejects.toThrow()
    const send = hook.result.current.executeLiveScreening(approval.plan_hash, evidence)
    await expect(hook.result.current.executeLiveScreening(approval.plan_hash, evidence)).rejects.toThrow()
    await expect(send).resolves.toBe('completed')
  })
  const dispatched = vi.mocked(request).mock.calls.filter(([path]) => path.endsWith('/execute'))
  expect(dispatched).toHaveLength(1)
  expect(JSON.parse(String(dispatched[0]?.[1]?.body))).toEqual({
    ...evidence, run_id: plan.run_id, expires_at: plan.expires_at,
    expected_plan_hash: approval.plan_hash, plan_signature: approval.plan_signature,
    confirmation: 'approve_exact_live_screening_at_zero_cost',
  })
  expect(hook.result.current.liveScreeningProposal).toBeNull()
  expect(vi.mocked(request).mock.calls.some(([path]) => path.endsWith('/runs/run-signed'))).toBe(true)
})
