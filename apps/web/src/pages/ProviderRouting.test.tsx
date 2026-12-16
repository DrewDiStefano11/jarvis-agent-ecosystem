import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { useAppStore } from '../state/AppStore'
import { Models } from './Models'

vi.mock('../state/AppStore', () => ({ useAppStore: vi.fn() }))
afterEach(() => {
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
})

function setup(saved = false) {
  const providers = {
    configureOperator: vi.fn(),
    setActive: vi.fn(),
    saveProvider: vi.fn(),
    checkMetadata: vi.fn(),
    data: {
      profiles: saved
        ? [
            {
              provider_name: 'gemini',
              integration: 'gemini',
              revision: 2,
              enabled: true,
              credential_configured: true,
              selected_model: 'model',
              priority: 1,
              model_assignments: {},
              state: 'activation_required',
            },
          ]
        : [],
      credential_storage: 'windows_dpapi',
      execution_mode: 'disabled',
      cloud_execution_enabled: false,
    },
  }
  vi.mocked(useAppStore).mockReturnValue({
    providers,
    runtime: { actorId: 'operator' },
  } as unknown as ReturnType<typeof useAppStore>)
  render(<Models />)
  return providers
}

it('hides operator and credential controls in showcase builds', () => {
  vi.stubEnv('VITE_SHOWCASE', 'true')
  const providers = setup()
  expect(screen.queryByLabelText('API key')).toBeNull()
  expect(providers.setActive).not.toHaveBeenCalled()
})

it('clears an unsaved key on integration change and saves only local routing fields', async () => {
  const providers = setup()
  fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'dummy_secret_not_persisted' } })
  fireEvent.change(screen.getByLabelText('Integration'), { target: { value: 'ollama' } })
  expect(screen.queryByLabelText('API key')).toBeNull()
  fireEvent.change(screen.getByLabelText('Exact model'), { target: { value: 'qwen3.5:4b' } })
  fireEvent.change(screen.getByLabelText('Context ceiling'), { target: { value: '2048' } })
  fireEvent.change(screen.getByLabelText('Model preference'), { target: { value: 'conserve' } })
  fireEvent.click(screen.getByText('Save provider'))
  await waitFor(() => expect(providers.saveProvider).toHaveBeenCalledOnce())
  const body = providers.saveProvider.mock.calls[0]![0]
  expect(body).toMatchObject({
    provider_name: 'ollama',
    integration: 'ollama',
    context_limit: 2048,
    routing_preference: 'conserve',
  })
  expect(body).not.toHaveProperty('api_key')
})

it('checks the saved revision only on request and confirms destructive removal', async () => {
  const providers = setup(true)
  expect(providers.checkMetadata).not.toHaveBeenCalled()
  expect(screen.queryByText(/Connected/)).toBeNull()
  fireEvent.click(screen.getByText('Test connection'))
  await waitFor(() => expect(screen.getByText('Edit gemini')).toBeEnabled())
  expect(providers.checkMetadata).toHaveBeenCalledWith('gemini', 2)
  fireEvent.click(screen.getByText('Edit gemini'))
  fireEvent.click(screen.getByLabelText('Remove stored credential'))
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
  fireEvent.click(screen.getByText('Save provider'))
  expect(providers.saveProvider).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  fireEvent.click(screen.getByText('Save provider'))
  await waitFor(() =>
    expect(providers.saveProvider).toHaveBeenCalledWith(
      expect.objectContaining({ enabled: false, clear_credential: true, expected_revision: 2 }),
    ),
  )
})

it('requires the provider-specific account identifier and masks the token', () => {
  setup()
  fireEvent.change(screen.getByLabelText('Integration'), { target: { value: 'cloudflare' } })
  expect(screen.getByLabelText('Cloudflare account ID')).toBeRequired()
  expect(screen.getByLabelText('API token')).toHaveAttribute('type', 'password')
})
