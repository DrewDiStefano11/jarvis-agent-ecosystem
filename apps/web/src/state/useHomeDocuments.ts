import { useCallback, useEffect, useRef, useState } from 'react'
import { documentFormats, documentsApi, MAX_DOCUMENT_BYTES, type LibraryDocument } from '../api/documents'
import { documentError } from './useDocuments'

interface Upload {
  id: string
  file: File
  progress: number
  error?: string
}

export function useHomeDocuments(linked: LibraryDocument[]) {
  const [additions, setAdditions] = useState<LibraryDocument[]>([])
  const [removed, setRemoved] = useState<string[]>([])
  const [uploads, setUploads] = useState<Upload[]>([])
  const [project, setProject] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [processing, setProcessing] = useState<LibraryDocument | null>(null)
  const generation = useRef(0)
  const working = useRef(false)
  const visible = [...linked.filter(item => !removed.includes(item.id)),
    ...additions.filter(item => !linked.some(saved => saved.id === item.id))]
  const scope = visible[0]?.projectId ?? (visible.length ? '' : project)
  const changed = additions.length > 0 || removed.length > 0

  const reset = useCallback(() => {
    generation.current++
    working.current = false
    setAdditions([])
    setRemoved([])
    setUploads([])
    setProject('')
    setError('')
    setBusy(false)
    setProcessing(null)
  }, [])

  function update(document: LibraryDocument) {
    setAdditions(current => {
      const next = current.filter(item => item.id !== document.id)
      return [...next, document]
    })
    setRemoved(current => current.filter(id => id !== document.id))
  }

  function add(document: LibraryDocument) {
    if (visible.some(item => item.id === document.id)) return
    if (visible.length + uploads.length >= 6) {
      setError('Choose up to six documents per conversation.')
      return
    }
    setError('')
    update(document)
  }

  async function run(work: (ticket: number) => Promise<void>) {
    if (working.current) return
    const ticket = generation.current
    working.current = true
    setBusy(true)
    setError('')
    try {
      await work(ticket)
    } catch (caught) {
      if (ticket === generation.current) setError(documentError(caught))
    } finally {
      if (ticket === generation.current) {
        working.current = false
        setProcessing(null)
        setBusy(false)
      }
    }
  }

  async function process(document: LibraryDocument, ticket: number) {
    setProcessing(document)
    try {
      const item = await documentsApi.process(document.id, document.projectId ?? '')
      if (ticket === generation.current) update(item)
    } finally {
      if (ticket === generation.current) setProcessing(null)
    }
  }

  async function upload(batch: Upload[], ticket: number) {
    for (const item of batch) {
      if (ticket !== generation.current) return
      let document: LibraryDocument
      try {
        document = await documentsApi.upload(item.file, scope, progress => {
          if (ticket === generation.current) setUploads(current => current.map(row =>
            row.id === item.id ? { ...row, progress, error: undefined } : row))
        })
      } catch (caught) {
        if (ticket === generation.current) setUploads(current => current.map(row =>
          row.id === item.id ? { ...row, error: documentError(caught) } : row))
        continue
      }
      if (ticket !== generation.current) return
      setUploads(current => current.filter(row => row.id !== item.id))
      update(document)
      if (document.status === 'failed' || document.status === 'pending') {
        try { await process(document, ticket) }
        catch (caught) {
          if (ticket === generation.current) setError(`${document.name}: ${documentError(caught)}`)
        }
      }
    }
  }

  function stage(files: File[]) {
    if (working.current) return
    const batch: Upload[] = []
    const issues: string[] = []
    for (const file of files) {
      const format = file.name.split('.').at(-1)?.toLowerCase() as typeof documentFormats[number]
      if (!file.name.includes('.') || !documentFormats.includes(format)) issues.push(`${file.name}: unsupported file type.`)
      else if (!file.size || file.size > MAX_DOCUMENT_BYTES) issues.push(`${file.name}: choose a non-empty file up to 12 MiB.`)
      else if (visible.length + uploads.length + batch.length >= 6) {
        issues.push('Choose up to six documents per conversation.')
        break
      } else batch.push({ id: crypto.randomUUID(), file, progress: 0 })
    }
    if (batch.length) {
      setUploads(current => [...current, ...batch])
      void run(ticket => upload(batch, ticket))
    }
    setError(issues.join(' '))
  }

  useEffect(() => {
    const pending = additions.filter(item => item.status === 'processing')
    if (!pending.length) return
    const controller = new AbortController()
    const interval = window.setInterval(() => {
      for (const item of pending) {
        void documentsApi.get(item.id, item.projectId ?? '', controller.signal).then(document => {
          if (!controller.signal.aborted) setAdditions(current => current.map(row => row.id === document.id ? document : row))
        }).catch(caught => {
          if (!controller.signal.aborted) {
            setAdditions(current => current.filter(row => row.id !== item.id))
            setError(`${item.name}: ${documentError(caught)}`)
          }
        })
      }
    }, 2500)
    return () => { controller.abort(); window.clearInterval(interval) }
  }, [additions])

  function remove(id: string) {
    setAdditions(current => current.filter(item => item.id !== id))
    if (linked.some(item => item.id === id)) setRemoved(current => [...current, id])
    setUploads(current => current.filter(item => item.id !== id))
  }

  return {
    visible: visible.map(item => processing?.id === item.id ? { ...item, status: 'processing' as const }
      : additions.find(current => current.id === item.id) ?? item),
    scope, setProject, changed, uploads, error, busy, reset, add, stage, remove,
    retryUpload: (item: Upload) => void run(ticket => upload([item], ticket)),
    retryProcessing: (document: LibraryDocument) => void run(ticket => process(document, ticket)),
  }
}
