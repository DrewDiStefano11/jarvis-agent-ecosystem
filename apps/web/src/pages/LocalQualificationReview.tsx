import { useState, type FormEvent } from 'react'
import { useLocalQualificationReview } from '../state/useLocalQualificationReview'

const approval = {
  scheduler_pin: 'Pinned in scheduler policy',
  planner_policy_required: 'Planner policy pin required',
  development_admission_required: 'Exact development admission approval required',
}

export function LocalQualificationReview({ actorId }: { actorId: string }) {
  const { result, review } = useLocalQualificationReview(actorId)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const digest = String(new FormData(event.currentTarget).get('profile') ?? '').trim().toLowerCase()
    setBusy(true)
    setError(false)
    try {
      await review(digest)
    } catch {
      setError(true)
    } finally {
      setBusy(false)
    }
  }

  return <section className="panel" aria-label="Local model qualifications">
    <h2>Local model qualifications</h2>
    <form onSubmit={event => void submit(event)}>
      <label>Saved profile SHA-256
        <input name="profile" required minLength={64} maxLength={64} pattern="[0-9A-Fa-f]{64}" spellCheck={false} autoComplete="off" />
      </label>
      <button type="submit" disabled={!actorId || busy}>{busy ? 'Loading…' : 'Review qualification'}</button>
    </form>
    <p>Open a saved profile from the host’s model-qualification directory. Actual dispatch checks the installed model again.</p>
    {error && <p role="alert">The profile could not be loaded. Check the saved SHA-256 and local operator permissions.</p>}
    {result.map(profile => <details key={profile.profile_sha256} open>
      <summary>{profile.provider} · {profile.model} · <time dateTime={profile.evaluated_at}>{new Date(profile.evaluated_at).toLocaleString()}</time></summary>
      <p>Suite {profile.suite_version} · Policy {profile.policy_version}</p>
      <p>Profile SHA-256 <code>{profile.profile_sha256}</code></p>
      <p>Installed model digest <code>{profile.model_digest}</code></p>
      {profile.roles.length === 0 && <p>This profile has no planner or coding result.</p>}
      {profile.roles.map(role => <section key={role.role}>
        <h3>{role.role === 'planner' ? 'Planning' : 'Coding'}</h3>
        <p>{role.qualification} · {role.score == null ? 'Unscored' : (role.score * 100).toFixed(1) + '%'}</p>
        <p>{role.meets_current_policy ? 'Meets current profile requirements' : 'Current qualification required'} · {approval[role.approval]}</p>
        <p>p95 latency {role.p95_latency_ms == null ? 'unavailable' : Math.round(role.p95_latency_ms) + ' ms'} · Input tokens {role.input_tokens ?? 'unreported'} · Output tokens {role.output_tokens ?? 'unreported'}</p>
      </section>)}
    </details>)}
  </section>
}
