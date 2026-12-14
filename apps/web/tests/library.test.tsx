import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { Library } from '../src/pages/Library'
import { useAppStore } from '../src/state/AppStore'

vi.mock('../src/state/AppStore', () => ({ useAppStore: vi.fn() }))

describe('Library verified archive workspace', () => {
  it('filters by format, searches, previews output, and inspects provenance', () => {
    const refresh = vi.fn().mockResolvedValue(undefined)
    const preview = vi.fn().mockResolvedValue(undefined)
    const download = vi.fn().mockResolvedValue(undefined)
    const selectTask = vi.fn()

    const artifacts = [
      {
        id: 'art-md',
        taskId: 'task-1',
        name: 'fitcore-roadmap.md',
        summary: 'Verified FitCore quarterly roadmap summary.',
        createdAt: '2026-01-15T10:00:00Z',
        resultHash: 'a'.repeat(64),
        review: {
          id: 'rev-1',
          executionId: 'exec-1',
          taskId: 'task-1',
          actorId: 'scout',
          commandId: 'cmd-1',
          decision: 'accept',
          resultHash: 'a'.repeat(64),
          artifactId: 'art-md',
          correctionTaskId: null,
          reviewedAt: '2026-01-15T10:05:00Z',
        },
      },
      {
        id: 'art-json',
        taskId: 'task-2',
        name: 'architecture-audit.json',
        summary: 'Machine-readable runtime boundary audit.',
        createdAt: '2026-01-15T11:00:00Z',
        resultHash: 'b'.repeat(64),
        review: {
          id: 'rev-2',
          executionId: 'exec-2',
          taskId: 'task-2',
          actorId: 'atlas',
          commandId: 'cmd-2',
          decision: 'accept',
          resultHash: 'b'.repeat(64),
          artifactId: 'art-json',
          correctionTaskId: null,
          reviewedAt: '2026-01-15T11:05:00Z',
        },
      },
    ]

    vi.mocked(useAppStore).mockReturnValue({
      results: {
        artifacts,
        previews: {
          'art-md': {
            summary: 'FitCore roadmap verified deliverable.',
            analysis: 'Detailed FitCore analysis.',
            recommendations: [{ title: 'Ship streak reminders', priority: 'high', description: 'Improve retention.' }],
            risks: [],
            assumptions: [],
            missingInformation: [],
          },
        },
        loading: false,
        error: '',
        refresh,
        preview,
        download,
      },
      tasks: [
        { id: 'task-1', title: 'FitCore Roadmap', projectId: 'fitcore', assignedAgentIds: ['scout'] },
        { id: 'task-2', title: 'Runtime Boundary Audit', projectId: 'jarvis-core', assignedAgentIds: ['atlas'] },
      ],
      agents: [{ id: 'scout', name: 'Scout' }, { id: 'atlas', name: 'Atlas' }],
      selectTask,
    } as unknown as ReturnType<typeof useAppStore>)

    render(<MemoryRouter><Library /></MemoryRouter>)

    expect(screen.getByRole('heading', { name: 'Library' })).toBeInTheDocument()
    expect(screen.getByText('2 of 2 outputs')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'fitcore-roadmap.md' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'architecture-audit.json' })).toBeInTheDocument()

    // Filter to JSON only
    fireEvent.click(screen.getByRole('button', { name: 'JSON (1)' }))
    expect(screen.queryByRole('heading', { name: 'fitcore-roadmap.md' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'architecture-audit.json' })).toBeInTheDocument()

    // Trigger Preview, Download, and Open source task on filtered JSON item
    fireEvent.click(screen.getByRole('button', { name: 'Preview output' }))
    expect(preview).toHaveBeenCalledWith(artifacts[1])
    fireEvent.click(screen.getByRole('button', { name: 'Download JSON' }))
    expect(download).toHaveBeenCalledWith(artifacts[1])
    fireEvent.click(screen.getByRole('button', { name: 'Open source task' }))
    expect(selectTask).toHaveBeenCalledWith('task-2')

    // Switch back to All and check Provenance tab
    fireEvent.click(screen.getByRole('button', { name: 'All (2)' }))
    fireEvent.click(screen.getByRole('tab', { name: 'Provenance' }))
    expect(screen.getByText('Verified SHA-256 Digest')).toBeInTheDocument()
  })
})
