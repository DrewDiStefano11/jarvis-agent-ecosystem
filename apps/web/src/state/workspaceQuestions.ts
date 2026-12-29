import type { Task } from '../types/contracts'

export function workspaceQuestion(input: string) {
  const query = input.trim().toLowerCase().replaceAll('’', "'").replace(/[?.!]+$/, '').replace(/\s+/g, ' ')
  if (/^what needs (my )?attention$/.test(query)) return 'attention'
  if (/^(what needs (my )?approval|what('s| is) (pending|awaiting) (my )?approval|show (me )?(my )?pending approvals)$/.test(query)) return 'approvals'
  if (/^(what are you (working on|doing)|what('s| is) (running|in progress|active)|show (me )?(my )?(active|running) tasks|which tasks are (running|active|in progress))( right now)?$/.test(query)) return 'active'
  if (/^(what('s| is) (queued|in the queue)|show (me )?(my )?queued tasks|which tasks are queued)$/.test(query)) return 'queued'
  if (/^(what are (the )?(current )?blockers|what('s| is) blocked|show (me )?(my )?blocked tasks|which tasks are blocked)$/.test(query)) return 'blocked'
  if (/^(what failed|show (me )?failed tasks|(what|which) tasks (have )?failed)$/.test(query)) return 'failed'
  if (/^(what('s| is) (done|completed)|show (me )?completed tasks|which tasks are (done|completed)|what tasks have you (actually )?completed)$/.test(query)) return 'completed'
  if (/^(daily briefing|give me a( daily)? briefing|summarize (today|work|workspace)|workspace summary|what happened|give me an update)$/.test(query)) return 'briefing'
  if (/^(which agents are active|show (me )?(the )?agents|agent status|who is working)$/.test(query)) return 'agents'
  if (/^(show (me )?(my )?projects|list projects|project status|how are my projects)$/.test(query)) return 'projects'
  if (/^(show (me )?(my )?(deliverables|artifacts|outputs)|what deliverables are ready|recent outputs|accepted deliverables)$/.test(query)) return 'deliverables'
  if (/^(system health|how is the system|system status|is everything healthy)$/.test(query)) return 'system'
  const match = /^(?:what(?:'s| is) (?:the )?status (?:of|for)|status (?:of|for)|status:|how is) (.+)$/.exec(query)
  if (match?.[1]) return { search: match[1] }
  return null
}

export type Question = NonNullable<ReturnType<typeof workspaceQuestion>>

export type SteeringAction = 'pause' | 'resume' | 'retry' | 'cancel'

export function parseSteeringCommand(input: string): SteeringAction | null {
  const query = input.trim().toLowerCase().replaceAll('’', "'").replace(/[?.!]+$/, '').replace(/\s+/g, ' ')
  if (/^(pause|stop working on|hold)( ((this|the|the current|current) )?(task|work|goal|job))?$/.test(query)) return 'pause'
  if (/^(resume|continue|unpause)( ((this|the|the current|current) )?(task|work|goal|job))?$/.test(query)) return 'resume'
  if (/^(retry|rerun|re-run)( ((this|the|the current|current) )?(task|work|goal|job))?$/.test(query)) return 'retry'
  if (/^(cancel|abort)( ((this|the|the current|current) )?(task|work|goal|job))?$/.test(query)) return 'cancel'
  return null
}

export function isExplicitDraft(input: string) {
  const text = input.trim()
  return !text.endsWith('?') && (
    /^(?:save|preserve|keep|record)\b[^.!?]*\b(?:as a draft|this draft|draft only)\b/i.test(text)
    || /^(?:draft only|save as draft)\b/i.test(text)
  )
}

export function isActionableGoal(input: string) {
  const text = input.trim()
  return !text.endsWith('?') && /^(?:prepare|draft|plan|write|create|build|implement|fix|update|investigate|verify|design|document|review|add|test|summarize|organize|audit|repair|reconcile|record|generate|set up|run|analyze|research|compare|check|benchmark|capture|produce)\b\s+\S/i.test(text)
}

export function needsClarification(input: string) {
  const text = input.trim()
  return text.endsWith('?') || /^(what|who|where|when|which|why|how|is|are|did|does|do I|can I|hello|hi|hey)\b/i.test(text)
}

export function matchesQuestion(task: Pick<Task, 'status' | 'blockedBy'>, question: Exclude<Question, object>) {
  if (question === 'blocked') return !['completed', 'cancelled', 'failed'].includes(task.status) && task.blockedBy.length > 0
  if (question === 'active') return ['planning', 'in_progress', 'assigned', 'retrying'].includes(task.status)
  if (question === 'attention' || question === 'briefing' || question === 'agents' || question === 'projects' || question === 'system' || question === 'deliverables') return false
  return task.status === question
}

// The completion flag alone does not establish when a task finished.
export function recordedCompletions(tasks: readonly Task[]) {
  return tasks
    .filter(task => task.status === 'completed' && task.completedAt && Number.isFinite(Date.parse(task.completedAt)))
    .sort((a, b) => Date.parse(b.completedAt!) - Date.parse(a.completedAt!) || b.id.localeCompare(a.id))
}

function hasBasicCredential(title: string) {
  for (const match of title.matchAll(/\bbasic\s+([^\s,;]+)/gi)) {
    const token = (match[1] ?? '').replace(/[.,;!?)]+$/, '')
    if (token.length >= 16 && /[A-Za-z]/.test(token) && /[0-9+/=_-]/.test(token)) return true
    if (token.length >= 4 && /^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=|[A-Za-z0-9+/]{4})$/.test(token)) {
      try {
        const bytes = Uint8Array.from(atob(token), char => char.charCodeAt(0))
        const decoded = new TextDecoder('utf-8', { fatal: true }).decode(bytes)
        if (decoded.includes(':') && !/\p{Cc}/u.test(decoded)) return true
      } catch {
        /* Not a UTF-8 base64 Basic credential. */
      }
    }
  }
  return false
}

// Match the Home conversation boundary before showing user-supplied task
// and approval labels in command answers, activity cards or review prompts.
export function taskLabel(title: string) {
  return /(?:api|private)[\s_-]*key|authorization|password|credential|secret|token|\bbearer\s+\S+/i.test(title)
    || /(?<![A-Za-z0-9-])(?:gh[pousr]_|github_pat_|sk-|gsk_)[A-Za-z0-9_-]+/i.test(title)
    || /(?<![A-Za-z0-9-])(?:AKIA[0-9A-Z]+|AIza[0-9A-Za-z_-]+)/.test(title)
    || hasBasicCredential(title)
    ? '[title withheld]' : title
}
