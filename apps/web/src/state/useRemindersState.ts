import { useCallback, useRef, useState } from 'react'
import { post, request } from '../api/client'

export const reminderKinds = {
  reminder: 'Reminder', commitment: 'Commitment', deadline: 'Deadline', follow_up: 'Follow-up',
} as const

export interface ReminderInput {
  title: string
  kind: keyof typeof reminderKinds
  localTime: string
  timeZone: string
  recurrence: 'once' | 'daily' | 'weekly'
  taskId: string | null
  projectId: string | null
}

export interface Reminder extends ReminderInput {
  id: string
  version: number
  state: 'active' | 'paused' | 'completed' | 'dismissed' | 'cancelled'
  dueAt: string
  snoozedUntil: string | null
}

type ReminderList = { asOf: string; items: Reminder[] }
export type ReminderAction = 'complete' | 'dismiss' | 'snooze' | 'pause' | 'resume' | 'cancel'

export function useRemindersState() {
  const [data, setData] = useState<ReminderList | null>(null)
  const [readError, setReadError] = useState('')
  const [writeError, setWriteError] = useState('')
  const [busy, setBusy] = useState(false)
  const writing = useRef(false)
  const generation = useRef(0)

  const reload = useCallback(async () => {
    const current = ++generation.current
    try {
      const listing = await request<ReminderList>('/api/reminders')
      if (!Array.isArray(listing?.items) || !Number.isFinite(Date.parse(listing.asOf))) {
        throw new Error('Reminder data is unavailable.')
      }
      if (current === generation.current) {
        setData(listing)
        setReadError('')
      }
    } catch (error) {
      if (current === generation.current) {
        setData(null)
        setReadError(error instanceof Error ? error.message : 'Could not load reminders.')
      }
    }
  }, [])

  const write = useCallback(async (send: () => Promise<Reminder>) => {
    if (writing.current) return false
    writing.current = true
    setBusy(true)
    setWriteError('')
    try {
      await send()
      return true
    } catch (error) {
      setWriteError(error instanceof Error ? error.message : 'Could not update the reminder.')
      return false
    } finally {
      await reload()
      writing.current = false
      setBusy(false)
    }
  }, [reload])

  function save(body: ReminderInput, identifier: string, version?: number) {
    return write(() => version === undefined
      ? post<Reminder>('/api/reminders', { ...body, id: identifier })
      : request<Reminder>(`/api/reminders/${identifier}`, {
        method: 'PUT', body: JSON.stringify({ ...body, version }),
      }))
  }

  function act(reminder: Reminder, action: ReminderAction, snoozeMinutes?: number) {
    return write(() => post<Reminder>(`/api/reminders/${reminder.id}/actions`, {
      version: reminder.version, action, snoozeMinutes,
    }))
  }

  return { data, busy, readError, writeError, reload, save, act }
}
