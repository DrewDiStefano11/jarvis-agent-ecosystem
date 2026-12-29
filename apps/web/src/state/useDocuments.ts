import { useEffect, useState } from 'react'
import {
  documentFormats, documentsApi, MAX_DOCUMENT_BYTES,
  type DocumentAnswer, type DocumentPage, type Evidence, type LibraryDocument,
} from '../api/documents'

interface Draft {
  id: string
  file: File
  progress: number | null
  error?: string
}

interface PreviewTarget {
  id: string
  index: number
}

export interface DocumentPreviewState extends PreviewTarget {
  item: LibraryDocument | null
  source: Evidence | null
  error: string
}

export function documentError(error: unknown) {
  return error instanceof Error ? error.message : 'The document request failed. Try again.'
}

export function useDocuments(project: string, conversation: string, initialPreview?: PreviewTarget) {
  const [list, setList] = useState<DocumentPage | null>(null)
  const [listError, setListError] = useState('')
  const [filters, setFilters] = useState({ q: '', format: '', offset: 0, linked: false })
  const [version, setVersion] = useState(0)
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [selected, setSelected] = useState<LibraryDocument[]>([])
  const [issues, setIssues] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [progress, setProgress] = useState('')
  const [answer, setAnswer] = useState<(DocumentAnswer & { question: string }) | null>(null)
  const [asking, setAsking] = useState(false)
  const [previewTarget, setPreviewTarget] = useState<PreviewTarget | null>(initialPreview ?? null)
  const [previewData, setPreviewData] = useState<{ target: PreviewTarget; state: DocumentPreviewState } | null>(null)
  const preview = previewTarget && (previewData?.target === previewTarget
    ? previewData.state : { ...previewTarget, item: null, source: null, error: '' })

  function refresh() {
    setVersion(value => value + 1)
  }

  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(() => {
      const params: Record<string, string> = { offset: String(filters.offset) }
      if (filters.q.trim()) params.q = filters.q.trim()
      if (filters.format) params.format = filters.format
      if (filters.linked && conversation) params.conversationId = conversation
      void documentsApi.list(project, params, controller.signal).then(value => {
        if (controller.signal.aborted) return
        setList(value)
        setListError('')
      }).catch(error => {
        if (controller.signal.aborted) return
        setListError(documentError(error))
      })
    }, 180)
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [project, conversation, filters, version])

  useEffect(() => {
    if (!previewTarget) return
    const { id, index } = previewTarget
    const controller = new AbortController()
    let item: LibraryDocument | null = null
    void documentsApi.get(id, project, controller.signal).then(async document => {
      if (controller.signal.aborted) return
      item = document
      const source = document.segments
        ? await documentsApi.section(id, index, project, controller.signal)
        : null
      if (!controller.signal.aborted) {
        setPreviewData({ target: previewTarget, state: { id, index, item, source, error: '' } })
      }
    }).catch(error => {
      if (!controller.signal.aborted) {
        setPreviewData({ target: previewTarget, state: { id, index, item, source: null, error: documentError(error) } })
      }
    })
    return () => controller.abort()
  }, [previewTarget, project, version])

  useEffect(() => {
    if (!list?.documents.some(document => document.status === 'processing')) return
    const timer = window.setInterval(() => setVersion(value => value + 1), 2500)
    return () => window.clearInterval(timer)
  }, [list])

  function stage(files: File[]) {
    const errors: string[] = []
    const added: Draft[] = []
    for (const file of files) {
      const extension = file.name.split('.').at(-1)?.toLowerCase() as typeof documentFormats[number]
      if (!documentFormats.includes(extension)) errors.push(`${file.name}: unsupported format.`)
      else if (file.size === 0 || file.size > MAX_DOCUMENT_BYTES) errors.push(`${file.name}: choose a non-empty file up to 12 MiB.`)
      else if (drafts.length + added.length >= 12) {
        errors.push('Up to 12 files can be staged at once. Add the remaining files after this batch.')
        break
      } else added.push({ id: crypto.randomUUID(), file, progress: null })
    }
    setDrafts(current => [...current, ...added])
    setIssues(errors)
  }

  function removeDraft(id: string) {
    setDrafts(current => current.filter(draft => draft.id !== id))
  }

  async function upload() {
    if (busy || !drafts.length) return
    setBusy(true)
    setIssues([])
    try {
      for (const draft of drafts) {
        setProgress('Uploading ' + draft.file.name)
        let document: LibraryDocument
        try {
          document = await documentsApi.upload(draft.file, project, progress => {
            setDrafts(current => current.map(item => item.id === draft.id ? { ...item, progress } : item))
          })
        } catch (error) {
          setDrafts(current => current.map(item => item.id === draft.id
            ? { ...item, progress: null, error: documentError(error) } : item))
          continue
        }
        removeDraft(draft.id)
        refresh()
        if (document.status !== 'pending' && document.status !== 'failed') continue
        try {
          setProgress('Processing ' + document.name)
          await documentsApi.process(document.id, project)
        } catch (error) {
          setIssues(current => [...current, `${document.name}: ${documentError(error)}`])
        }
      }
    } finally {
      setProgress('')
      setBusy(false)
      refresh()
    }
  }

  async function process(document: LibraryDocument) {
    setBusy(true)
    setProgress('Processing ' + document.name)
    setIssues([])
    try { await documentsApi.process(document.id, project) }
    catch (error) { setIssues([documentError(error)]) }
    finally {
      setProgress('')
      setBusy(false)
      refresh()
    }
  }

  async function remove(document: LibraryDocument) {
    setBusy(true)
    setIssues([])
    try {
      await documentsApi.delete(document.id, project)
      setSelected(current => current.filter(item => item.id !== document.id))
      if (answer?.evidence.some(source => source.documentId === document.id)) setAnswer(null)
      setPreviewTarget(current => current?.id === document.id ? null : current)
      setPreviewData(current => current?.target.id === document.id ? null : current)
      refresh()
      return true
    } catch (error) {
      setIssues([documentError(error)])
      return false
    } finally { setBusy(false) }
  }

  function toggle(document: LibraryDocument) {
    const isSelected = selected.some(item => item.id === document.id)
    if (!isSelected && selected.length >= 6) {
      setIssues(['Choose up to six documents per question.'])
      return
    }
    setSelected(isSelected ? selected.filter(item => item.id !== document.id) : [...selected, document])
    setAnswer(null)
    setIssues([])
  }

  async function attach() {
    if (!conversation || !selected.length || busy) return false
    setBusy(true)
    setIssues([])
    try {
      await documentsApi.attach(project, selected.map(item => item.id), conversation)
      refresh()
      return true
    } catch (error) {
      setIssues([documentError(error)])
      return false
    } finally { setBusy(false) }
  }

  async function ask(question: string, mode: 'answer' | 'evidence') {
    if (asking || !selected.length || !question.trim()) return
    setAsking(true)
    setIssues([])
    setAnswer(null)
    try {
      const text = question.trim()
      const result = await documentsApi.question(project, selected.map(item => item.id), text, mode, conversation)
      setAnswer({ ...result, question: text })
      if (conversation && filters.linked) refresh()
    } catch (error) { setIssues([documentError(error)]) }
    finally { setAsking(false) }
  }

  function openPreview(id: string, index = 1) {
    setPreviewTarget({ id, index })
  }

  function closePreview() {
    setPreviewTarget(null)
    setPreviewData(null)
  }

  return {
    preview, openPreview, closePreview, list, listError, filters, setFilters, refresh, drafts, stage, removeDraft,
    busy, progress, upload, process, remove, selected, toggle, answer, asking, ask, attach, issues,
  }
}
