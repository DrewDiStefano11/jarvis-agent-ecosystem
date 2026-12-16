import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import ResultMarkdown from './ResultMarkdown'

test('renders tables and code as inert content with no external loads or navigation', () => {
  const text = [
    '| Task | State |', '| --- | --- |', '| Report | Pending |', '',
    '[Details](https://example.org) ![Picture](https://example.org/photo.png)',
    '<script>alert(1)</script>', '', '```ts', 'const answer = 42', '```',
  ].join('\n')
  const { container } = render(<ResultMarkdown text={text}/>)
  expect(screen.getByRole('cell', { name: 'Pending' })).toBeVisible()
  expect(screen.getByText('Details')).toBeVisible()
  expect(container.querySelector('pre code')).toHaveTextContent('const answer = 42')
  expect(container.querySelector('script, img, a, iframe')).toBeNull()
})
