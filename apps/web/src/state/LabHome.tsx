import { useRef, useState, type FormEvent } from 'react'
import type { ProviderProfile } from './useProviderConfigurationState'
import { GoalInput } from '../components/GoalInput'
import { modelReferences } from './providerCatalog'

type Mode = 'connections' | 'compare' | 'prompt'
type Observation = {
  provider: string
  model: string
  test: string
  status: string
  models?: string[]
  response?: string
  passed?: boolean
  latency_ms?: number
  input_tokens?: number
  output_tokens?: number
  remaining_requests?: number
  reset_at?: string
  retry_after?: number
}
type Report = { id: string; goal: string; status: string; steps: number; observations: Observation[] }
type Snapshot = {
  bootstrap?: Bootstrap
  profiles: ProviderProfile[]
  history: Report[]
  benchmarks: Record<string, string>
}
type Bootstrap = {
  id: string
  plan_hash: string
  plan: {
    request_body: unknown
    profile_revision: number
    endpoint: string
    expires_at: string
    token_reservation: number
    policy_digest: string
    evidence: { account_id: string; model: string }
  }
  verified_response?: { ok: true }
  result_code?: string
  input_tokens?: number
  output_tokens?: number
  latency_ms?: number
  status: string
  quota_observation: unknown
}
const names = {
  mistral: 'Mistral',
  cohere: 'Cohere',
  openrouter: 'OpenRouter',
  groq: 'Groq',
  gemini: 'Google Gemini',
  cloudflare: 'Cloudflare Workers AI',
}
type Name = keyof typeof names
type Evidence = Record<string, unknown>

export function requestedMode(goal: string): Mode {
  if (
    /\b(compare|benchmark|rank|test|check|verify)\b/i.test(goal) &&
    /\b(providers?|models?|keys?|apis?)\b/i.test(goal)
  )
    return /\b(only|just)\b/i.test(goal) && /connection|keys?|catalog/i.test(goal)
      ? 'connections'
      : 'compare'
  return 'prompt'
}

function Results({ report }: { report: Report }) {
  const rows = report.observations
  const scores = [...new Set(rows.map((r) => r.provider))]
    .map((name) => {
      const samples = rows.filter((r) => r.provider === name && typeof r.passed === 'boolean')
      return { name, score: samples.filter((r) => r.passed).length, n: samples.length }
    })
    .filter((s) => s.n === 3)
    .sort((a, b) => b.score - a.score)
  return (
    <article className="panel">
      <h3>{report.goal}</h3>
      <p>
        {report.status} · {rows.length} of {report.steps} planned steps recorded
      </p>
      {scores.length > 0 && (
        <p>
          Completed suites by correct answers ·{' '}
          {scores.map((s) => s.name + ' ' + s.score + '/3').join(' · ')}
        </p>
      )}
      {rows.map((r) => (
        <section key={r.provider + r.test}>
          <strong>
            {r.provider} / {r.model} · {r.test}
          </strong>
          <p>
            {r.status.replaceAll('_', ' ')} {r.passed != null && (r.passed ? '· pass' : '· fail')}{' '}
            {r.retry_after != null && ' · retry after ' + r.retry_after + 's'}
          </p>
          {r.models && (
            <details>
              <summary>{r.models.length} models returned</summary>
              {r.models.join(' · ')}
            </details>
          )}
          {r.response != null && (
            <>
              <pre>{r.response}</pre>
              <small>
                {r.latency_ms?.toFixed(0) ?? 'Unknown'} ms · Input {r.input_tokens ?? 'unknown'} · Output{' '}
                {r.output_tokens ?? 'unknown'} tokens · Ledger remaining{' '}
                {r.remaining_requests ?? 'unknown'} · Reset {r.reset_at ?? 'unknown'}
              </small>
            </>
          )}
        </section>
      ))}
    </article>
  )
}

export function LabHome() {
  const auth = useRef('')
  const [data, setData] = useState<Snapshot>()
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [name, setName] = useState<Name>('groq')
  const [goal, setGoal] = useState('')
  const [evidence, setEvidence] = useState<Record<string, Evidence>>({})
  const [prepared, setBootstrap] = useState<Bootstrap>()
  const bootstrap = prepared ?? data?.bootstrap
  const [all, setAll] = useState(false)
  const [mode, setMode] = useState<Mode | 'auto'>('auto')
  const current = data?.profiles.find((p) => p.provider_name === name)
  const action = mode === 'auto' ? requestedMode(goal) : mode
  const targets = (data?.profiles ?? []).filter(
    (p) => p.credential_configured && (all || p.provider_name === name),
  )
  const catalog = data?.history
    .flatMap((r) => r.observations)
    .find((r) => r.provider === name && r.models?.length)?.models
  async function call<T>(route: string, body: unknown = {}): Promise<T> {
    const response = await fetch('/lab/' + route, {
      method: 'POST',
      cache: 'no-store',
      redirect: 'error',
      headers: { 'Content-Type': 'application/json', 'X-Jarvis-Operator': auth.current },
      body: JSON.stringify(body),
    })
    const value = await response.json()
    if (!response.ok) throw new Error(value.error ?? 'Request refused')
    return value
  }
  async function refresh() {
    setData(await call<Snapshot>('state'))
  }
  async function perform(work: () => Promise<void>) {
    setBusy(true)
    setMessage('')
    try {
      await work()
      await refresh()
    } catch (e) {
      setMessage(
        e instanceof Error ? e.message : 'Check connection and refresh history before retrying.',
      )
    } finally {
      setBusy(false)
    }
  }
  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const f = new FormData(event.currentTarget)
    const key = String(f.get('key') ?? '')
    const remove = f.has('remove')
    ;(event.currentTarget.elements.namedItem('key') as HTMLInputElement).value = ''
    if (
      (remove || (key && current?.credential_configured)) &&
      !window.confirm(
        remove
          ? 'Remove this stored key? Revoke it separately at the provider.'
          : 'Replace this stored key?',
      )
    )
      return
    void perform(async () => {
      await call('save', {
        provider_name: name,
        integration: name,
        selected_model: f.get('model'),
        expected_revision: current?.revision ?? 0,
        clear_credential: remove,
        api_key: remove ? null : key || null,
        cloudflare_account_id: f.get('account') || null,
      })
      setEvidence({ ...evidence, [name]: {} })
      setBootstrap(undefined)
      setMessage('Saved. Test the connection to check model access.')
    })
  }
  function run(which: Mode, profiles: ProviderProfile[], objective: string) {
    const plan = profiles.map((p) => ({
      name: p.provider_name,
      model: p.selected_model,
      revision: p.revision,
      allowance:
        which !== 'connections' && evidence[p.provider_name]?.provider
          ? evidence[p.provider_name]
          : null,
    }))
    const count = plan.filter((t) => t.allowance).length * (which === 'compare' ? 3 : 1)
    if (which !== 'connections' && !count) {
      setMessage('Verify the free account and quota below first.')
      return
    }
    if (
      !window.confirm(
        plan
          .map((t) => t.name + ' / ' + t.model + (t.allowance ? ' · inference' : ' · catalog only'))
          .join('\n') +
          '\nApprove ' +
          count +
          ' free requests maximum, 256 output tokens each?\n' +
          (which === 'compare'
            ? Object.values(data!.benchmarks).join('\n')
            : which === 'prompt'
              ? objective
              : 'No prompt will be sent.'),
      )
    )
      return
    void perform(async () => {
      const timer = setInterval(() => void refresh().catch(() => undefined), 4000)
      try {
        await call('run', {
          id: crypto.randomUUID(),
          targets: plan,
          mode: which,
          goal: objective,
          approval: count ? 'approve_exact_free_tests' : 'catalog_only',
        })
      } finally {
        clearInterval(timer)
      }
    })
  }
  function verify(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!current) return
    const f = new FormData(event.currentTarget)
    const now = new Date()
    const grant: Evidence = {
      provider: name,
      integration: name,
      credential_env: 'LAB_KEY',
      account_id: f.get('account'),
      credential_fingerprint: current.credential_fingerprint,
      shared_bucket: name,
      models: [current.selected_model],
      verified_at: now.toISOString(),
      valid_until: new Date(+now + 900000).toISOString(),
      evidence_reference: f.get('source'),
      nonbillable: true,
      automatic_recharge: false,
      billing_enabled: false,
      credit_consumption: false,
    }
    if (name !== 'groq')
      Object.assign(grant, {
        remaining_requests: Number(f.get('remaining')),
        window_start: new Date(String(f.get('start'))).toISOString(),
        resets_at: new Date(String(f.get('reset'))).toISOString(),
      })
    if (name === 'groq' && (!bootstrap || bootstrap.status === 'prepared')) {
      const record = {
        account_id: grant.account_id,
        model: current.selected_model,
        credential_fingerprint: current.credential_fingerprint,
        plan: 'Free',
        nonbillable: true,
        automatic_recharge: false,
        billing_enabled: false,
        credit_consumption: false,
        verified_at: grant.verified_at,
        valid_until: grant.valid_until,
        evidence_references: [grant.evidence_reference],
        account_key_association_confirmed: true,
        limits: Object.fromEntries(['rpm', 'rpd', 'tpm', 'tpd'].map((k) => [k, Number(f.get(k))])),
      }
      void perform(async () => {
        const bytes = await crypto.subtle.digest(
          'SHA-256',
          new TextEncoder().encode(JSON.stringify(record)),
        )
        const evidence_digest = Array.from(new Uint8Array(bytes), (b) =>
          b.toString(16).padStart(2, '0'),
        ).join('')
        const plan = await call<Bootstrap>('prepare', {
          provider_name: 'groq',
          expected_revision: current.revision,
          account_evidence: { ...record, evidence_digest },
        })
        setBootstrap(plan)
        setEvidence({ ...evidence, groq: grant })
        setMessage('Review the one-request Groq plan below. Preparation sends no inference.')
      })
      return
    }
    setEvidence({ ...evidence, [name]: grant })
    setMessage('Evidence attached for up to 15 minutes. Review the exact test before sending.')
  }
  return (
    <main className="lab">
      <header>
        <strong>JARVIS / PRIVATE TESTING</strong>
        {data && <button onClick={() => location.reload()}>Lock</button>}
      </header>
      {message && <p role="status">{message}</p>}
      {!data ? (
        <form
          className="panel"
          onSubmit={(event) => {
            event.preventDefault()
            auth.current = String(new FormData(event.currentTarget).get('token'))
            event.currentTarget.reset()
            void perform(async () => {})
          }}
        >
          <h1>Unlock provider testing</h1>
          <label>
            Operator token
            <input required name="token" type="password" autoComplete="off" />
          </label>
          <button disabled={busy}>Unlock</button>
        </form>
      ) : (
        <fieldset disabled={busy}>
          <h1>Home</h1>
          <form
            className="panel"
            onSubmit={(event) => {
              event.preventDefault()
              run(action, targets, goal.trim())
            }}
          >
            <GoalInput
              value={goal}
              onChange={(event) => {
                setGoal(event.target.value)
                if (
                  /\ball\b/i.test(event.target.value) &&
                  requestedMode(event.target.value) !== 'prompt'
                )
                  setAll(true)
              }}
              required
              placeholder="Test all configured free providers and compare results"
            />
            <label>
              Workflow
              <select value={mode} onChange={(e) => setMode(e.target.value as Mode | 'auto')}>
                <option value="auto">Auto · {action}</option>
                <option value="connections">Connections only</option>
                <option value="prompt">Send exact prompt</option>
                <option value="compare">Compare three fixed benchmarks</option>
              </select>
            </label>
            <label>
              <input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />
              All configured providers
            </label>
            <p id="submission-scope">
              {targets
                .map(
                  (p) =>
                    p.provider_name +
                    (evidence[p.provider_name]?.provider ? ' · evidence attached' : ' · checks only'),
                )
                .join(' / ') || 'Save a key below first.'}
            </p>
            <button disabled={!targets.length || !goal.trim()}>Review tests</button>
          </form>
          <h2>Resources &amp; AI Providers</h2>
          <nav>
            {(Object.keys(names) as Name[]).map((n) => (
              <button
                key={n}
                aria-pressed={n === name}
                onClick={() => {
                  setName(n)
                  setMessage('')
                  setBootstrap(undefined)
                }}
              >
                {names[n]} ·{' '}
                {data.profiles.some((p) => p.provider_name === n && p.credential_configured)
                  ? 'key stored'
                  : 'not configured'}
              </button>
            ))}
          </nav>
          <form className="panel" key={name + current?.revision} onSubmit={save}>
            <label>
              Exact model
              <input
                name="model"
                required
                list="catalog"
                defaultValue={current?.selected_model ?? modelReferences[name][0]?.id}
              />
            </label>
            <datalist id="catalog">
              {(catalog ?? modelReferences[name].map((m) => m.id)).map((id) => (
                <option key={id}>{id}</option>
              ))}
            </datalist>
            <small>
              Suggestions require verification. Last successful check for this revision ·{' '}
              {current?.last_verified_at ?? 'unknown'}
            </small>
            {name === 'cloudflare' && (
              <label>
                Account ID
                <input
                  name="account"
                  required
                  pattern="[a-fA-F0-9]{32}"
                  defaultValue={current?.cloudflare_account_id ?? ''}
                />
              </label>
            )}
            <label>
              API key or token
              <input
                type="password"
                autoComplete="new-password"
                name="key"
                required={!current?.credential_configured}
                placeholder={current?.credential_configured ? 'Leave blank to keep current key' : ''}
              />
            </label>
            {current?.credential_configured && (
              <label>
                <input type="checkbox" name="remove" />
                Remove stored credential
              </label>
            )}
            <button>Save</button>
            {current?.credential_configured && (
              <button type="button" onClick={() => run('connections', [current], 'Check ' + name)}>
                Test connection
              </button>
            )}
          </form>
          {name === 'mistral' || name === 'cohere' ? (
            <p>Catalog only. Enter the model ID to check.</p>
          ) : (
            current?.credential_configured && (
              <details className="panel" key={'verify' + name + current.revision}>
                <summary>Verify free access for {name}</summary>
                <p>
                  Use the provider dashboard. Never paste a key here. Unknown quota means connection
                  checks only.
                </p>
                {name === 'groq' && (
                  <>
                    <p>
                      Enter the four verified console limits below or upload existing
                      GroqAccountEvidence. Key fingerprint · {current.credential_fingerprint}
                    </p>
                    <input
                      type="file"
                      accept=".json"
                      aria-label="Groq account evidence"
                      onChange={(e) => {
                        const file = e.target.files?.[0]
                        if (file && file.size <= 65536)
                          void perform(async () =>
                            setBootstrap(
                              await call<Bootstrap>('prepare', {
                                provider_name: name,
                                expected_revision: current.revision,
                                account_evidence: JSON.parse(await file.text()),
                              }),
                            ),
                          )
                      }}
                    />
                    {bootstrap && (
                      <>
                        <p>
                          {bootstrap.plan.endpoint} / {bootstrap.plan.evidence.model} / account{' '}
                          {bootstrap.plan.evidence.account_id} / revision{' '}
                          {bootstrap.plan.profile_revision}
                        </p>
                        <p>
                          One request, $0 ceiling, {bootstrap.plan.token_reservation} tokens reserved.
                          Expires {bootstrap.plan.expires_at}. Policy {bootstrap.plan.policy_digest}
                        </p>
                        <pre>{JSON.stringify(bootstrap.plan.request_body, null, 2)}</pre>
                        {bootstrap.verified_response && (
                          <>
                            <h3>Verified Groq response</h3>
                            <pre>{JSON.stringify(bootstrap.verified_response)}</pre>
                            <p>
                              Input {bootstrap.input_tokens ?? 'unknown'} / Output{' '}
                              {bootstrap.output_tokens ?? 'unknown'} tokens /{' '}
                              {bootstrap.latency_ms?.toFixed(0) ?? 'unknown'} ms
                            </p>
                          </>
                        )}
                        <p>{bootstrap.result_code}</p>
                        <p>
                          {bootstrap.status} · {bootstrap.plan_hash}
                        </p>
                        {(bootstrap.status === 'prepared' || bootstrap.status === 'approved') && (
                          <button
                            onClick={() => {
                              if (window.confirm('Approve the exact one-request Groq bootstrap?'))
                                void perform(async () =>
                                  setBootstrap(
                                    await call<Bootstrap>('bootstrap', {
                                      id: bootstrap.id,
                                      expected_plan_hash: bootstrap.plan_hash,
                                      confirmation: 'approve_exactly_one_groq_request',
                                    }),
                                  ),
                                )
                            }}
                          >
                            Approve this one request
                          </button>
                        )}
                        <pre>{JSON.stringify(bootstrap.quota_observation, null, 2)}</pre>
                      </>
                    )}
                  </>
                )}
                <form onSubmit={verify}>
                  <label>
                    Verified account or project ID
                    <input name="account" required defaultValue={current.cloudflare_account_id ?? ''} />
                  </label>
                  <label>
                    Account evidence reference
                    <input name="source" required placeholder="Dashboard reference, without secrets" />
                  </label>
                  {name === 'groq' && (!bootstrap || bootstrap.status === 'prepared') && (
                    <>
                      <p>
                        Verify this key belongs to the Free account. Use its actual limits. The browser
                        hashes this operator record for the evidence digest.
                      </p>
                      {['rpm', 'rpd', 'tpm', 'tpd'].map((k) => (
                        <label key={k}>
                          {k.toUpperCase()}
                          <input name={k} required type="number" min="1" />
                        </label>
                      ))}
                    </>
                  )}
                  {name !== 'groq' && (
                    <>
                      <label>
                        Verified requests remaining
                        <input name="remaining" type="number" required min="1" max="1000000" />
                      </label>
                      <label>
                        Quota window start · local time
                        <input name="start" type="datetime-local" required />
                      </label>
                      <label>
                        Reset · local time
                        <input name="reset" type="datetime-local" required />
                      </label>
                    </>
                  )}
                  <label>
                    <input required type="checkbox" />I verified this key, account and model are free
                    with no billing, credit use, automatic recharge or paid fallback.
                  </label>
                  <button>
                    {name === 'groq' && (!bootstrap || bootstrap.status === 'prepared')
                      ? 'Prepare one Groq test'
                      : 'Attach evidence'}
                  </button>
                </form>
              </details>
            )
          )}
          <h2>Test history</h2>
          <button onClick={() => void perform(async () => {})}>Refresh history</button>
          {data.history.map((r) => (
            <Results report={r} key={r.id} />
          ))}
        </fieldset>
      )}
      {busy && <p role="status">Working · results are saved after each step.</p>}
    </main>
  )
}
