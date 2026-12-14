import type { Task } from '../types/contracts'

export function projectGroups(tasks: Task[]) {
  const groups = new Map<string, Task[]>()
  for (const task of tasks) {
    const key = task.projectId ?? ''
    const group = groups.get(key) ?? []
    group.push(task)
    groups.set(key, group)
  }
  return new Map([...groups].sort(([a], [b]) => !a ? 1 : !b ? -1 : a.localeCompare(b)))
}

// Display suggestions only. Never use inferred subjects for authority or retrieval.
export function subjectFor(text: string) {
  if (/\bjarvis\b/i.test(text)) return 'Jarvis'
  if (/\b(business|venture|revenue|market|startup)\b/i.test(text)) return 'Business'
  if (/\b(research|compare|investigate|study)\b/i.test(text)) return 'Research'
  if (/\b(app|software|repository|bug|code|release|api|feature|tests?)\b/i.test(text)) return 'Development'
  if (/\b(personal|vacation|trip|family)\b/i.test(text)) return 'Personal'
  return 'General'
}

export function suggestProject(text: string, ids: string[]) {
  const words = new Set(text.toLowerCase().split(/[^a-z0-9._:-]+/).map(word => word.replace(/[.:]+$/, '')))
  const matches = ids.filter(id => id.length >= 3 && words.has(id.toLowerCase()))
  return matches.length === 1 ? matches[0] : undefined
}
