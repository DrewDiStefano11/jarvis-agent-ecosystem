import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'
import { PersonalMemory } from '../src/pages/PersonalMemory'
import { PersonalMemoryRecord } from '../src/components/PersonalMemoryRecord'
import { memoryDraftFromTurn } from '../src/state/personalMemory'

const api = vi.hoisted(() => ({
  request: vi.fn(),
  post: vi.fn(),
  open: vi.fn(),
  newConversation: vi.fn(),
}))

vi.mock('../src/api/client', () => ({ request: api.request, post: api.post }))
vi.mock('../src/state/AppStore', () => ({
  useAppStore: () => ({
    tasks: [{ projectId: 'north' }],
    chat: { open: api.open, busy: false },
    goals: { newConversation: api.newConversation, busy: false },
  }),
}))

beforeEach(() => {
  vi.resetAllMocks()
  api.request.mockResolvedValue([])
})

function renderMemory() {
  return render(
    <MemoryRouter initialEntries={['/memory/personal']}>
      <Routes>
        <Route path="/memory/personal" element={<PersonalMemory />} />
        <Route path="/" element={<h1>Home fixture</h1>} />
      </Routes>
    </MemoryRouter>,
  )
}

test('searches the existing conversation store and reopens the selected thread in Home', async () => {
  api.request.mockImplementation(async (path: string) => path.endsWith('/conversations/search') ? [{
    conversationId: 'chat-saved',
    title: 'First project thread',
    excerpt: 'Personalized release note',
    observedAt: '2026-05-01T12:00:00Z',
    projectId: 'north',
  }] : [])
  renderMemory()
  await screen.findByText('No matching memories.')
  fireEvent.change(screen.getByLabelText('Search saved conversations'), { target: { value: 'release' } })
  fireEvent.change(screen.getByLabelText('Conversation project'), { target: { value: 'north' } })
  fireEvent.click(screen.getByRole('button', { name: 'Find conversations' }))
  expect(await screen.findByText('Personalized release note')).toBeInTheDocument()
  const matching = api.request.mock.calls.find(([path]) => path.endsWith('/conversations/search'))
  expect(JSON.parse(matching?.[1].body)).toEqual({ query: 'release', projectId: 'north' })
  fireEvent.click(screen.getByRole('button', { name: 'Open conversation' }))
  expect(await screen.findByRole('heading', { name: 'Home fixture' })).toBeInTheDocument()
  expect(api.newConversation).toHaveBeenCalledOnce()
  expect(api.open).toHaveBeenCalledWith('chat-saved')
})

test('saves a preference and refreshes the filtered memory list', async () => {
  api.post.mockResolvedValue({})
  renderMemory()
  await screen.findByText('No matching memories.')
  fireEvent.click(screen.getByRole('button', { name: 'Add memory' }))
  fireEvent.change(screen.getByLabelText('Memory', { exact: true }), { target: { value: 'Use short bullets' } })
  fireEvent.change(screen.getByLabelText('Category', { selector: 'dialog select' }), {
    target: { value: 'preference' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Save memory' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/personal-memory', expect.objectContaining({
    text: 'Use short bullets', category: 'preference',
  })))
  await waitFor(() => expect(api.request).toHaveBeenCalledTimes(2))
})

test('reviews a Home preference before saving it in the source project', async () => {
  api.request.mockResolvedValue({ projectId: 'north', recallEnabled: false })
  api.post.mockResolvedValue({})
  render(
    <PersonalMemoryRecord projects={[{ id: 'north', title: 'North' }]}
      source={{
        conversationId: 'chat-saved', turnId: 'turn-a', title: 'North conversation',
        userText: 'I prefer silent notifications. Can you check the schedule?',
      }}
      onClose={vi.fn()} onSaved={vi.fn()}
    />,
  )
  expect(screen.getByLabelText('Memory', { exact: true })).toHaveValue('I prefer silent notifications.')
  expect(screen.getByLabelText('Category')).toHaveValue('preference')
  await waitFor(() => expect(screen.getByLabelText('Project')).toHaveValue('north'))
  expect(api.post).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Save memory' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/personal-memory', expect.objectContaining({
    category: 'preference', text: 'I prefer silent notifications.', projectId: 'north',
    conversationId: 'chat-saved', turnId: 'turn-a',
  })))
})

test.each([
  ['Remember that North uses Postgres.', 'North uses Postgres.', 'fact'],
  ['Can you check the schedule?', '', 'fact'],
  ['Our launch is in May. Can you check the schedule?', 'Our launch is in May.', 'fact'],
  ['Do I prefer silent notifications?', '', 'fact'],
])('extracts a reviewable memory from %s', (text, expected, category) => {
  expect(memoryDraftFromTurn(text)).toEqual({ text: expected, category })
})
