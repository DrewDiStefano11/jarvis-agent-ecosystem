import { describe, expect, it } from 'vitest'
import { render } from '@testing-library/react'
import { WorkspaceAtmosphereCanvas } from '../components/WorkspaceAtmosphereCanvas'

describe('WorkspaceAtmosphereCanvas', () => {
  it('renders cleanly across variants without throwing in jsdom', () => {
    const variants = ['orbital', 'lattice', 'telemetry', 'flow', 'aura'] as const
    for (const variant of variants) {
      const { container, unmount } = render(
        <WorkspaceAtmosphereCanvas variant={variant} intensity={0.4} />,
      )
      const wrap = container.querySelector('.ws-atmosphere-wrap')
      const canvas = container.querySelector('canvas.ws-atmosphere-canvas')
      expect(wrap).not.toBeNull()
      expect(wrap?.getAttribute('aria-hidden')).toBe('true')
      expect(canvas).not.toBeNull()
      unmount()
    }
  })
})
