import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { documentsApi, type LibraryDocument } from '../src/api/documents'
import { Documents } from '../src/pages/Documents'

const { chatRefresh } = vi.hoisted(() => ({ chatRefresh: vi.fn() }))
vi.mock('../src/state/AppStore', () => ({
  useAppStore: () => ({
    tasks: [],
    chat: { items: [{ id: 'chat-fixture', title: 'Fixture conversation' }], historyError: '', refresh: chatRefresh },
  }),
}))
vi.mock('../src/api/documents', async importOriginal => ({
  ...await importOriginal<typeof import('../src/api/documents')>(),
  documentsApi: { list: vi.fn(), get: vi.fn(), upload: vi.fn(), process: vi.fn(), question: vi.fn(), section: vi.fn(), delete: vi.fn() },
}))

const document: LibraryDocument = {
  id: 'fixture-document', name: 'fixture.pdf', format: 'pdf', mediaType: 'application/pdf',
  segments: 2, status: 'ready', issue: null, size: 294, projectId: null, createdAt: '2026-01-01T00:00:00Z',
}
const passage = {
  documentId: document.id, fileName: document.name, segment: 2, text: 'Second page evidence',
  location: { page: 2, section: null, worksheet: null, rowStart: null, rowEnd: null, cells: null },
}
const api = vi.mocked(documentsApi)

beforeEach(() => {
  vi.clearAllMocks()
  api.list.mockResolvedValue({ documents: [document], more: false })
})

describe('Documents Library view', () => {
  it('stages multiple files and removes a draft before upload and extraction', async () => {
    api.upload.mockImplementation(async (_file, _project, progress) => {
      progress(50)
      return { ...document, status: 'pending' }
    })
    api.process.mockResolvedValue(document)
    render(<MemoryRouter><Documents /></MemoryRouter>)
    const files = [new File(['synthetic'], 'fixture.pdf', { type: 'application/pdf' }), new File(['remove'], 'draft.txt')]
    fireEvent.drop(screen.getByText('Drop files here or choose files'), { dataTransfer: { files } })
    fireEvent.click(screen.getByRole('button', { name: 'Remove draft.txt from upload' }))
    fireEvent.click(screen.getByRole('button', { name: 'Upload and process' }))
    await waitFor(() => expect(api.process).toHaveBeenCalledWith(document.id, ''))
    expect(api.upload).toHaveBeenCalledTimes(1)
    expect(api.upload.mock.calls[0]?.[0].name).toBe('fixture.pdf')
  })

  it('selects a saved file, reports omitted passages and opens the cited page', async () => {
    api.question.mockResolvedValue({
      warnings: ['Using selected passages within the evidence budget.'], model: 'local',
      evidence: [passage], blocks: [{ text: 'Answer from page two.', citations: [1] }],
    })
    api.get.mockResolvedValue(document)
    api.section.mockResolvedValue(passage)
    render(<MemoryRouter initialEntries={['/library/documents?conversation=chat-fixture']}><Documents /></MemoryRouter>)
    expect(screen.getByRole('option', { name: 'Fixture conversation' })).toBeInTheDocument()
    expect(chatRefresh).toHaveBeenCalledTimes(1)
    fireEvent.click(await screen.findByRole('checkbox', { name: 'fixture.pdf' }))
    fireEvent.change(screen.getByRole('textbox', { name: 'Question' }), { target: { value: 'What does page two say?' } })
    fireEvent.click(screen.getByRole('button', { name: 'Ask local model' }))
    expect(await screen.findByText('Using selected passages within the evidence budget.')).toBeInTheDocument()
    expect(api.question).toHaveBeenCalledWith('', [document.id], 'What does page two say?', 'answer', 'chat-fixture')
    const answers = screen.getByRole('region', { name: 'Ask about documents' })
    fireEvent.click(within(answers).getAllByRole('button', { name: 'fixture.pdf · Page 2' })[0]!)
    const inspector = screen.getByRole('complementary', { name: 'Document preview' })
    expect(await within(inspector).findByText('Second page evidence')).toBeInTheDocument()
    expect(api.section.mock.calls[0]?.slice(0, 3)).toEqual([document.id, 2, ''])
  })

  it('shows retryable processing errors and requires confirmation to delete', async () => {
    const failed = { ...document, status: 'failed' as const, segments: 0, issue: 'Malformed PDF.' }
    api.list.mockResolvedValue({ documents: [failed], more: false })
    api.get.mockResolvedValueOnce(failed).mockResolvedValue(document)
    api.section.mockResolvedValue({ ...passage, segment: 1 })
    api.process.mockImplementation(async () => {
      api.list.mockResolvedValue({ documents: [document], more: false })
      return document
    })
    api.delete.mockResolvedValue(undefined)
    render(<MemoryRouter><Documents /></MemoryRouter>)
    expect(await screen.findByText('Malformed PDF.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }))
    const inspector = screen.getByRole('complementary', { name: 'Document preview' })
    expect(await within(inspector).findByText('Malformed PDF.')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await within(inspector).findByText('Second page evidence')).toBeInTheDocument()
    expect(within(inspector).queryByText('Malformed PDF.')).not.toBeInTheDocument()
    expect(api.process).toHaveBeenCalledWith(document.id, '')
    await waitFor(() => expect(screen.getByRole('button', { name: 'Delete' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    expect(api.delete).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Delete permanently' }))
    await waitFor(() => expect(api.delete).toHaveBeenCalledWith(document.id, ''))
  })
})
