import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, test, vi } from 'vitest'
import { HomeAcceptedWork } from '../src/components/HomeAcceptedWork'

const request = vi.hoisted(() => vi.fn())
vi.mock('../src/api/client', async importOriginal => ({
  ...await importOriginal<typeof import('../src/api/client')>(), request,
}))
vi.mock('../src/state/AppStore', () => ({
  useAppStore: () => ({
    results: { artifacts: [
      { id: 'north-result', taskId: 'north-task', name: 'North checklist' },
      { id: 'south-result', taskId: 'south-task', name: 'South checklist' },
    ] },
    tasks: [
      { id: 'north-task', projectId: 'north' },
      { id: 'south-task', projectId: 'south' },
    ],
  }),
}))

test('saves a scoped selection and answers privately from the restored references', async () => {
  const references = [{
    artifactId: 'north-result', sourceTaskId: 'north-task', reviewId: 'review',
    executionId: 'execution', resultHash: 'a'.repeat(64),
  }]
  let selected: typeof references = []
  request.mockImplementation(async (path: string, init: RequestInit) => {
    expect(init.headers).toEqual({ 'X-Jarvis-Actor-Id': 'reviewer' })
    expect(init.cache).toBe('no-store')
    if (init.method === 'PUT') {
      expect(JSON.parse(String(init.body))).toEqual({ artifactIds: ['north-result'] })
      selected = references
    }
    if (path.endsWith('/answer')) {
      expect(JSON.parse(String(init.body))).toEqual({
        artifactIds: ['north-result'], text: 'Summarize the checklist',
      })
      return { reply: 'A private fixture answer.', model: 'fixture:local', references }
    }
    return { projectId: 'north', references: selected }
  })
  const drawer = (
    <MemoryRouter><HomeAcceptedWork conversationId="saved" actorId="reviewer" onClose={() => {}} /></MemoryRouter>
  )
  const first = render(drawer)
  const option = await screen.findByRole<HTMLOptionElement>('option', { name: 'North checklist' })
  expect(screen.queryByRole('option', { name: 'South checklist' })).toBeNull()
  option.selected = true
  fireEvent.click(screen.getByRole('button', { name: 'Save selection' }))
  await screen.findByRole('button', { name: 'Ask about saved selection' })
  first.unmount()

  const reopened = render(drawer)
  expect((await screen.findByRole<HTMLOptionElement>('option', { name: 'North checklist' })).selected).toBe(true)
  fireEvent.change(screen.getByLabelText('Question about selected work'), { target: { value: 'Summarize the checklist' } })
  fireEvent.click(screen.getByRole('button', { name: 'Ask about saved selection' }))
  expect(await screen.findByText('A private fixture answer.')).toBeInTheDocument()
  expect(screen.getByText('fixture:local')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'North checklist' })).toHaveAttribute('href', '/library?artifact=north-result')
  reopened.unmount()
  expect(screen.queryByText('A private fixture answer.')).toBeNull()
})
