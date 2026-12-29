import { act, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { expect, test, vi } from 'vitest'
import { TaskCreateForm } from '../src/components/TaskCreateForm'
import { Tasks } from '../src/pages/Tasks'

const { refresh } = vi.hoisted(() => ({ refresh: vi.fn() }))
vi.mock('../src/state/AppStore', () => ({
  useAppStore: () => ({
    refresh, tasks: [], agents: [], approvals: [], runtime: { identities: [] },
    system: {}, connection: 'connected', selectTask: vi.fn(), selectAgent: vi.fn(),
  }),
}))

test('an explicit assignment from a project keeps its scope and original requirements', async () => {
  refresh.mockResolvedValue(undefined)
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ data: { id: 'project-task' } }) })
  vi.stubGlobal('fetch', fetch)
  const user = userEvent.setup()
  render(<MemoryRouter initialEntries={['/tasks?project=fitcore']}><Tasks/></MemoryRouter>)
  await user.click(screen.getByRole('button', { name: 'New task' }))
  const description = 'Prepare a CSV for April. Use only approved inputs. Flag any missing totals.'
  await user.type(screen.getByLabelText('Title'), 'Prepare April totals')
  await user.type(screen.getByLabelText('Description'), description)
  expect(fetch).not.toHaveBeenCalled()
  await user.click(screen.getByRole('button', { name: 'Create task' }))
  expect(await screen.findByText('Task created and queued')).toBeInTheDocument()
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(JSON.parse(fetch.mock.calls[0]![1].body)).toEqual({
    title: 'Prepare April totals', description, priority: 'medium', projectId: 'fitcore',
  })
  expect(screen.getByRole('button', { name: 'Clear project filter' })).toBeInTheDocument()
})

test('finishing creation after navigation does not redirect the operator back to the old form', async () => {
  refresh.mockClear()
  let finishRefresh!: () => void
  refresh.mockReturnValue(new Promise<void>(resolve => { finishRefresh = resolve }))
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ data: { id: 'created-task' } }) }))
  const onCreated = vi.fn()
  const form = render(<TaskCreateForm onCreated={onCreated}/>)
  await userEvent.type(screen.getByLabelText('Title'), 'Create before navigation')
  await userEvent.type(screen.getByLabelText('Description'), 'An operator can leave while status refresh is pending.')
  await userEvent.click(screen.getByRole('button', { name: 'Create task' }))
  await waitFor(() => expect(refresh).toHaveBeenCalledOnce())
  form.unmount()
  await act(async () => { finishRefresh() })
  expect(onCreated).not.toHaveBeenCalled()
})

test('templates fill editable requirements and submit only through existing task creation', async () => {
  refresh.mockReset().mockResolvedValue(undefined)
  const fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ data: { id: 'templated-task' } }) })
  vi.stubGlobal('fetch', fetch)
  try {
    render(<TaskCreateForm projectId="fixture-project" onCreated={vi.fn()} />)
    await userEvent.selectOptions(screen.getByLabelText('Start from a template'), 'Review a spreadsheet')
    expect(screen.getByLabelText('Title')).toHaveValue('Review a spreadsheet')
    expect((screen.getByLabelText('Description') as HTMLTextAreaElement).value).toContain('sheet and cell references')
    expect(fetch).not.toHaveBeenCalled()
    await userEvent.type(screen.getByLabelText('Description'), ' Check January totals.')
    await userEvent.click(screen.getByRole('button', { name: 'Create task' }))
    await waitFor(() => expect(fetch).toHaveBeenCalledOnce())
    const [url, init] = fetch.mock.calls[0]!
    expect(url).toMatch(/\/api\/tasks$/)
    expect(JSON.parse(init.body)).toEqual({
      title: 'Review a spreadsheet',
      description: expect.stringContaining('Check January totals.'),
      priority: 'medium',
      projectId: 'fixture-project',
    })
  } finally {
    vi.unstubAllGlobals()
  }
})

test('whitespace-only descriptions do not create tasks', async () => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const user = userEvent.setup()
  render(<TaskCreateForm onCreated={vi.fn()}/>)
  await user.type(screen.getByLabelText('Title'), 'Unclear request')
  await user.type(screen.getByLabelText('Description'), '    ')
  await user.click(screen.getByRole('button', { name: 'Create task' }))
  expect(screen.getByRole('alert')).toHaveTextContent('excluding surrounding whitespace')
  expect(fetch).not.toHaveBeenCalled()
})
