import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { LabHome, requestedMode } from '../state/LabHome'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

it('classifies provider goals without granting approval', () => {
  expect(requestedMode('Test all configured free AI providers. Verify which API keys work.')).toBe(
    'compare',
  )
  expect(requestedMode('Check API keys only')).toBe('connections')
  expect(requestedMode('Explain a queue')).toBe('prompt')
})

it('keeps credentials out of state, reviews a bounded goal and loads history', async () => {
  const state = {
    profiles: [] as object[],
    history: [] as object[],
    benchmarks: { coding: 'a', reasoning: 'b', structured: 'c' },
  }
  const requests: Record<string, unknown>[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, options: RequestInit) => {
      const payload = JSON.parse(String(options.body))
      if (url === '/lab/save') {
        expect(payload.api_key).toBe('test-credential')
        state.profiles.push({
          provider_name: 'openrouter',
          selected_model: 'model:free',
          revision: 1,
          credential_configured: true,
        })
      }
      if (url === '/lab/run') {
        requests.push(payload)
        state.history.push({
          id: payload.id,
          goal: 'Reviewed goal',
          steps: 1,
          status: 'finished',
          observations: [
            {
              provider: 'openrouter',
              model: 'model:free',
              test: 'catalog',
              status: 'catalog_confirmed',
            },
          ],
        })
      }
      return new Response(JSON.stringify(state))
    }),
  )
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  render(<LabHome />)
  fireEvent.change(screen.getByLabelText('Operator token'), { target: { value: 'x'.repeat(40) } })
  fireEvent.click(screen.getByText('Unlock'))
  fireEvent.click(await screen.findByText(/OpenRouter/))
  fireEvent.change(await screen.findByLabelText('API key or token'), {
    target: { value: 'test-credential' },
  })
  fireEvent.click(screen.getByText('Save'))
  await screen.findByText('Test connection')
  expect(screen.getByLabelText('API key or token')).toHaveValue('')
  fireEvent.change(screen.getByLabelText('Describe your goal'), {
    target: { value: 'Test all configured free providers' },
  })
  fireEvent.click(screen.getByText('Review tests'))
  expect(requests).toHaveLength(0)
  fireEvent.click(screen.getByText('Test connection'))
  expect(confirm).toHaveBeenCalledOnce()
  expect(requests).toHaveLength(0)
  confirm.mockReturnValue(true)
  fireEvent.click(screen.getByText('Test connection'))
  await waitFor(() => expect(screen.getByText('Reviewed goal')).toBeVisible())
  expect(requests[0]).toMatchObject({ mode: 'connections', approval: 'catalog_only' })
  expect(JSON.stringify(requests)).not.toContain('test-credential')
})

it('requires exact Groq approval before reporting its receipt and running a Home prompt', async () => {
  const calls: string[] = []
  const plan = {
    id: 'bootstrap',
    plan_hash: 'hash',
    status: 'prepared',
    plan: {
      evidence: { account_id: 'test', model: 'test-model' },
      profile_revision: 1,
      request_body: { model: 'test-model' },
    },
  }
  const state = {
    profiles: [
      {
        provider_name: 'groq',
        revision: 1,
        credential_configured: true,
        credential_fingerprint: 'a'.repeat(64),
        selected_model: 'test-model',
      },
    ],
    history: [] as object[],
    benchmarks: {},
  }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, options: RequestInit) => {
      const body = JSON.parse(String(options.body))
      if (url === '/lab/state') return new Response(JSON.stringify(state))
      calls.push(url)
      if (url === '/lab/prepare') {
        expect(body.account_evidence.evidence_digest).toMatch(/^[a-f0-9]{64}$/)
        return new Response(JSON.stringify(plan))
      }
      if (url === '/lab/bootstrap') {
        expect(body.expected_plan_hash).toBe('hash')
        return new Response(
          JSON.stringify({
            ...plan,
            status: 'succeeded',
            verified_response: { ok: true },
            input_tokens: 12,
            output_tokens: 7,
            latency_ms: 55,
          }),
        )
      }
      expect(body.targets[0].allowance.credential_fingerprint).toBe('a'.repeat(64))
      expect(body.approval).toBe('approve_exact_free_tests')
      expect(body.mode).toBe('prompt')
      state.history.push({
        goal: body.goal,
        id: body.id,
        steps: 2,
        status: 'finished',
        observations: [
          { provider: 'groq', test: 'prompt', status: 'answered', response: 'Test response' },
        ],
      })
      return new Response('{}')
    }),
  )
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  render(<LabHome />)
  fireEvent.change(screen.getByLabelText('Operator token'), { target: { value: 'x'.repeat(40) } })
  fireEvent.click(screen.getByText('Unlock'))
  fireEvent.click(await screen.findByText('Verify free access for groq'))
  for (const [label, value] of Object.entries({
    'Verified account or project ID': 'test',
    'Account evidence reference': 'fixture',
    RPM: '10',
    RPD: '100',
    TPM: '8000',
    TPD: '200000',
  })) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } })
  }
  fireEvent.click(screen.getByLabelText(/I verified/))
  fireEvent.click(screen.getByText('Prepare one Groq test'))
  const approve = await screen.findByText('Approve this one request')
  expect(calls).toEqual(['/lab/prepare'])
  fireEvent.click(approve)
  await screen.findByText(/Input 12 . Output 7 tokens/)
  fireEvent.change(screen.getByLabelText('Describe your goal'), {
    target: { value: 'Return a greeting' },
  })
  fireEvent.click(screen.getByText('Review tests'))
  await screen.findByText('Test response')
  expect(calls).toEqual(['/lab/prepare', '/lab/bootstrap', '/lab/run'])
})
