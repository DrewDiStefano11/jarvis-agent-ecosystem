import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { BenchmarkHistory } from './BenchmarkHistory'

afterEach(() => vi.restoreAllMocks())

describe('BenchmarkHistory', () => {
  it('loads recorded runs on demand without starting a request', async () => {
    const refresh = vi.fn().mockResolvedValue(undefined)
    render(<BenchmarkHistory runs={[]} refresh={refresh} />)
    expect(screen.getByText('No recorded Groq smoke runs.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Export JSON' })).not.toBeInTheDocument()
    expect(refresh).not.toHaveBeenCalled()
    await userEvent.click(screen.getByRole('button', { name: 'Refresh benchmark results' }))
    expect(refresh).toHaveBeenCalledTimes(1)
  })

  it('shows a history error when loading fails', async () => {
    const refresh = vi.fn().mockRejectedValue(new Error('intercepted failure'))
    render(<BenchmarkHistory runs={null} refresh={refresh} />)
    await userEvent.click(screen.getByRole('button', { name: 'Refresh benchmark results' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Benchmark history could not be refreshed.')
  })
})
