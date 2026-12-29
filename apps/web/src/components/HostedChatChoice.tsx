import { useState } from 'react'
import { ApiError, request } from '../api/client'
import type { HostedChoice } from '../state/useConversationState'

interface Props {
  message: string
  actorId?: string
  send: (route: HostedChoice) => Promise<void>
}

// Mounted only for an eligible new chat. Only the checked text and operator can use the offer.
export function HostedChatChoice({ actorId, message, send }: Props) {
  const [offer, setOffer] = useState<{ route: HostedChoice; message: string } | null>(null)
  const route = offer?.message === message ? offer.route : null
  const [checking, setChecking] = useState(false)
  const [notice, setNotice] = useState('')

  async function check() {
    if (!actorId) {
      setNotice('Select a local model operator in Provider management first.')
      return
    }
    setChecking(true)
    setNotice('')
    try {
      const { integration, provider, model } = await request<Omit<HostedChoice, 'actorId'>>(
        '/api/conversations/qualified-route',
        { cache: 'no-store', redirect: 'error', headers: { 'X-Jarvis-Actor-Id': actorId } },
      )
      if (typeof integration !== 'string' || !/^[a-z][a-z0-9_]{0,39}$/.test(integration)
        || typeof provider !== 'string' || typeof model !== 'string'
        || !/^[a-zA-Z0-9_.-]{1,120}$/.test(provider) || !/^[@a-zA-Z0-9_.:/+-]{1,200}$/.test(model)
        || integration.length + provider.length + model.length > 189) throw new Error()
      setOffer({ route: { actorId, integration, provider, model }, message })
    } catch (caught) {
      setNotice(caught instanceof ApiError && caught.status === 403
        ? 'Select a local model operator in Provider management first.'
        : 'No approved free hosted model is available right now. No message was sent.')
    } finally {
      setChecking(false)
    }
  }

  return route ? (
    <div className="draft-policy" style={{ overflowWrap: 'anywhere' }}>
      <span>
        Share this text with {route.integration} using {route.model} (profile {route.provider}). No history or attachments.
        {' '}Leave out private information. The reply is saved locally. No automatic retry or fallback.
      </span>
      <button type="button" className="link-button" onClick={() => { setOffer(null); void send(route) }}>
        Send only this message to {route.integration} / {route.model}
      </button>
      <button type="button" className="link-button" onClick={() => setOffer(null)}>Keep local</button>
    </div>
  ) : (
    <>
      <button type="button" className="link-button" disabled={checking} onClick={() => void check()}>
        {checking ? 'Checking availability…' : 'Check hosted option'}
      </button>
      {notice && <span>{notice}</span>}
    </>
  )
}
