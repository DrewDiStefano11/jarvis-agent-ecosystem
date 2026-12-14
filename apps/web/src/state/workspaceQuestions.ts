import type { Task } from '../types/contracts'

export function workspaceQuestion(input: string) {
  const query = input.trim().toLowerCase().replaceAll('’', "'").replace(/[?.!]+$/, '').replace(/\s+/g, ' ')
  if (/^(what needs (my )?(approval|attention)|what('s| is) (pending|awaiting) (my )?approval|show (me )?(my )?pending approvals)$/.test(query)) return 'approvals'
  if (/^(what('s| is) (running|in progress|active)|show (me )?(my )?(active|running) tasks|which tasks are (running|active|in progress))( right now)?$/.test(query)) return 'active'
  if (/^(what('s| is) (queued|in the queue)|show (me )?(my )?queued tasks|which tasks are queued)$/.test(query)) return 'queued'
  if (/^(what('s| is) blocked|show (me )?(my )?blocked tasks|which tasks are blocked)$/.test(query)) return 'blocked'
  if (/^(what failed|show (me )?failed tasks|which tasks failed)$/.test(query)) return 'failed'
  if (/^(what('s| is) (done|completed)|show (me )?completed tasks|which tasks are (done|completed))$/.test(query)) return 'completed'
  const match = /^(?:what(?:'s| is) (?:the )?status (?:of|for)|status (?:of|for)|status:|how is) (.+)$/.exec(query)
  if (match?.[1]) return { search: match[1] }
  return null
}

export type Question = NonNullable<ReturnType<typeof workspaceQuestion>>

export function needsClarification(input: string) {
  const text = input.trim()
  return text.endsWith('?') || /^(what|who|where|when|which|why|how|is|are|did|does|do I|can I|hello|hi|hey)\b/i.test(text)
}

export function matchesQuestion(task: Pick<Task, 'status' | 'blockedBy'>, question: Exclude<Question, object>) {
  if (question === 'blocked') return task.blockedBy.length > 0
  if (question === 'active') return ['planning', 'in_progress', 'retrying'].includes(task.status)
  return task.status === question
}
