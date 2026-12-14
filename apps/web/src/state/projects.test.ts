import { expect, test } from 'vitest'
import { tasks } from '../api/sampleRecords'
import { projectGroups, subjectFor, suggestProject } from './projects'

test('groups exact project IDs separately from unassigned tasks without mutating records', () => {
  const items = ['core', 'Core', 'core', null, 'unassigned'].map((projectId, index) => ({
    ...tasks[0]!, id: String(index), projectId,
  }))
  const groups = projectGroups(items)
  expect(groups.size).toBe(4)
  expect(groups.get('core')).toEqual([items[0], items[2]])
  expect(groups.get('')).toEqual([items[3]])
  expect(items[3]?.projectId).toBeNull()
  expect([...groups.keys()].at(-1)).toBe('')
})

test('suggestions require a single named project and do not infer scope from a topic', () => {
  expect(suggestProject('Improve FitCore.', ['fitcore', 'app'])).toBe('fitcore')
  expect(suggestProject('FitCore and App', ['fitcore', 'app'])).toBeUndefined()
  expect(suggestProject('FitCore', ['fitcore', 'FitCore'])).toBeUndefined()
  expect(subjectFor('Review Jarvis routing')).toBe('Jarvis')
  expect(subjectFor('Research business ideas')).toBe('Business')
})
