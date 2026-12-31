import { useCallback, useEffect, useRef, useState } from 'react'
import { post, request } from '../api/client'

const endpoint = '/api/personal-memory'

export const memoryCategories = {
  preference: 'Preference',
  fact: 'Fact',
  instruction: 'Instruction',
  project_note: 'Project note',
} as const

export const memorySources = {
  user_provided: 'User provided',
  inferred: 'Inferred',
  model_generated: 'Model generated',
} as const

export type MemoryCategory = keyof typeof memoryCategories
export type MemorySource = keyof typeof memorySources
export type MemoryStatus = 'active' | 'suggested' | 'superseded'

export interface MemoryDraft {
  text: string
  category: MemoryCategory
  projectId: string | null
  topic: string | null
  expiresAt: string | null
  conversationId?: string | null
  turnId?: string | null
}

export interface MemoryRecord extends MemoryDraft {
  id: string
  status: MemoryStatus
  source: MemorySource
  revision: number
  createdAt: string
  updatedAt: string
  conversationId: string | null
  turnId: string | null
  supersedesId: string | null
}

export interface ConversationMatch {
  conversationId: string
  turnId: string
  title: string
  excerpt: string
  observedAt: string
  projectId: string | null
}

export type MemoryTurnSource = Pick<ConversationMatch, 'conversationId' | 'turnId' | 'title'> & {
  projectId?: string | null
  userText?: string
}

export function memoryDraftFromTurn(text: string) {
  const statement = text.trim()
  const explicit = statement.match(/^remember(?: that)?[,:]?\s+(.+)/i)?.[1]
  const sentence = (explicit ?? statement).split(/(?<=[.!?])\s+|\n/).find(part =>
    /^i (?:prefer|like|use|work on)\b|^(?:my|our)\s+/i.test(part) && !part.endsWith('?'),
  )
  const candidate = sentence ?? (explicit && !explicit.endsWith('?') ? explicit : '')
  return {
    text: Array.from(candidate).slice(0, 800).join(''),
    category: /^i (?:prefer|like)\b/i.test(candidate) ? 'preference' as const : 'fact' as const,
  }
}

export interface SavedConversationSummary {
  completedTurns: number
  updatedAt: string
  stale: boolean
  excerpts: { turnId: string; userExcerpt: string; assistantExcerpt: string }[]
}

export interface RecallControls {
  recallEnabled: boolean
}

export interface ConversationControls extends RecallControls {
  projectId: string | null
}

function searchPath(path: string, filters: Record<string, string>) {
  const params = new URLSearchParams(Object.entries(filters).filter(([, value]) => value !== ''))
  return `${path}?${params}`
}

export function explainMemoryError(error: unknown) {
  return error instanceof Error ? error.message : 'Personal memory could not be reached.'
}

export function useMemorySearch<T>(path: string) {
  const [items, setItems] = useState<T[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const lastQuery = useRef<Record<string, string>>({})
  const active = useRef<AbortController | null>(null)

  useEffect(() => () => active.current?.abort(), [])

  const search = useCallback(async (filters: Record<string, string> = lastQuery.current) => {
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    lastQuery.current = filters
    setItems([])
    setLoading(true)
    setError('')
    try {
      const matches = await request<T[]>(path, {
        method: "POST",
        body: JSON.stringify(Object.fromEntries(Object.entries(filters).filter(([, value]) => value))),
        cache: 'no-store',
        signal: controller.signal,
      })
      if (!controller.signal.aborted) setItems(matches)
    } catch (caught) {
      if (!controller.signal.aborted) setError(explainMemoryError(caught))
    } finally {
      if (!controller.signal.aborted) setLoading(false)
    }
  }, [path])

  return { items, loading, error, search }
}

export function usePersonalMemory() {
  const records = useMemorySearch<MemoryRecord>(`${endpoint}/search`)
  const conversations = useMemorySearch<ConversationMatch>(`${endpoint}/conversations/search`)
  return { records, conversations }
}

function write<T>(path: string, method: 'PATCH' | 'PUT', body: unknown) {
  return request<T>(path, { method, body: JSON.stringify(body), cache: 'no-store' })
}

function conversationPath(id: string) {
  return `${endpoint}/conversations/${encodeURIComponent(id)}`
}

export const memoryActions = {
  getControls: (signal: AbortSignal) => request<RecallControls>(
    `${endpoint}/controls`, { signal, cache: 'no-store' },
  ),
  setControls: (controls: RecallControls) => write<RecallControls>(`${endpoint}/controls`, 'PUT', controls),
  preview: (query: string, conversationId?: string) => post<MemoryRecord[]>(
    `${endpoint}/recall-preview`, { query, conversationId },
  ),
  create: (draft: MemoryDraft) => post<MemoryRecord>(endpoint, draft),
  correct: (record: MemoryRecord, draft: MemoryDraft) => write<MemoryRecord>(
    `${endpoint}/${record.id}`, 'PATCH', {
      text: draft.text,
      expiresAt: draft.expiresAt,
      revision: record.revision,
    },
  ),
  approve: (record: MemoryRecord) => post<MemoryRecord>(
    `${endpoint}/${record.id}/approve`, { revision: record.revision },
  ),
  remove: (record: MemoryRecord) => request<null>(
    searchPath(`${endpoint}/${record.id}`, { revision: String(record.revision) }),
    { method: 'DELETE', cache: 'no-store' },
  ),
  getConversationControls: (id: string, signal: AbortSignal) => request<ConversationControls>(
    conversationPath(id), { signal, cache: 'no-store' },
  ),
  setConversationControls: (id: string, controls: ConversationControls) => write<ConversationControls>(
    conversationPath(id), 'PUT', controls,
  ),
  getSummary: (id: string, signal: AbortSignal) => request<SavedConversationSummary | null>(
    `${conversationPath(id)}/summary`, { signal, cache: 'no-store' },
  ),
  saveSummary: (id: string) => post<SavedConversationSummary>(`${conversationPath(id)}/summary`),
  deleteSummary: (id: string) => request<null>(`${conversationPath(id)}/summary`, {
    method: 'DELETE', cache: 'no-store',
  }),

}
