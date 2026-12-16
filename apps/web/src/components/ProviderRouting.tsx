import type { ProviderMetadata, ProviderProfile } from '../state/useProviderConfigurationState'
import '../styles/providerRouting.css'

export const integrations = {
  mistral: 'Mistral',
  cohere: 'Cohere',
  groq: 'Groq',
  gemini: 'Google Gemini',
  cloudflare: 'Cloudflare Workers AI',
  openrouter: 'OpenRouter',
  ollama: 'Ollama',
}

const guidance: Record<string, string> = {
  authentication_failed: 'Check the key and its read permissions, then test again.',
  unavailable: 'Endpoint unavailable. Check connectivity before retrying.',
  invalid_catalog: 'Catalog could not be verified. No routing changes were made.',
  rate_limited: 'Rate limited. Wait for the provider reset before testing again.',
}

export function ConnectionReport({
  profile,
  result,
}: {
  profile: ProviderProfile
  result?: ProviderMetadata
}) {
  const usage = profile.usage
  const confirmed = result?.state === 'catalog_confirmed'
  return (
    <div className="provider-report">
      <p>
        {profile.enabled ? 'Enabled' : 'Disabled'} ·{' '}
        {profile.integration === 'ollama' ? 'Local only' : 'Free only'} · Priority {profile.priority}
      </p>
      {result && (
        <p role="status">
          {confirmed
            ? result.exact_model_available
              ? 'Connected · selected model listed'
              : 'Connected · selected model not listed'
            : (guidance[result.state] ?? 'Connection unverified')}
        </p>
      )}
      <p>
        Last successful model check ·{' '}
        {profile.last_verified_at
          ? new Date(profile.last_verified_at).toLocaleString()
          : 'Unverified for this revision'}
      </p>
      {confirmed && (
        <details>
          <summary>Catalog · {result.models.length} models</summary>
          <p>Catalog access does not verify inference, capabilities or free allowance.</p>
          <ul>
            {result.models.map((model) => (
              <li key={model}>
                <code>{model}</code>
              </li>
            ))}
          </ul>
        </details>
      )}
      {usage && (
        <dl>
          <div>
            <dt>Remaining request budget</dt>
            <dd>
              {usage.remaining_requests === 0 ? 'Exhausted' : (usage.remaining_requests ?? 'Unknown')}
            </dd>
          </div>
          <div>
            <dt>Window reset</dt>
            <dd>{usage.resets_at ? new Date(usage.resets_at).toLocaleString() : 'Unknown'}</dd>
          </div>
          {usage.requests_24h != null && (
            <>
              <div>
                <dt>Local requests · 24h</dt>
                <dd>{usage.requests_24h}</dd>
              </div>
              <div>
                <dt>Reported tokens · 24h</dt>
                <dd>{usage.reported_tokens_24h ?? 'Unknown'}</dd>
              </div>
              <div>
                <dt>Unmeasured requests</dt>
                <dd>{usage.unmeasured_requests}</dd>
              </div>
            </>
          )}
        </dl>
      )}
      {usage?.blocked_until && (
        <p>Rate limited until {new Date(usage.blocked_until).toLocaleString()}</p>
      )}
      {usage && (
        <p>Local budget reflects recorded reservations. External usage may leave less capacity.</p>
      )}
    </div>
  )
}

export function RoutingFields({ profile }: { profile?: ProviderProfile }) {
  return (
    <fieldset>
      <legend>Routing safeguards · $0 paid ceiling</legend>
      <label>
        Model preference
        <select name="routing_preference" defaultValue={profile?.routing_preference ?? 'balanced'}>
          <option value="balanced">Category assignments</option>
          <option value="conserve">Lightweight for short text</option>
          <option value="coding">Prefer coding</option>
          <option value="reasoning">Prefer reasoning</option>
          <option value="reliability">Health latency at equal priority</option>
        </select>
      </label>
      <label>
        Attempts per model call
        <input
          name="request_limit"
          type="number"
          min="1"
          max="10"
          defaultValue={profile?.request_limit ?? ''}
          placeholder="Use stricter task limits"
        />
      </label>
      <label>
        Context ceiling
        <input
          name="context_limit"
          type="number"
          min="1"
          max="10000000"
          defaultValue={profile?.context_limit ?? ''}
          placeholder="Optional estimate"
        />
      </label>
      <label>
        Maximum output tokens
        <input
          name="output_limit"
          type="number"
          min="1"
          max="1000000"
          defaultValue={profile?.output_limit ?? ''}
          placeholder="Optional limit"
        />
      </label>
      <label>
        <input
          name="allow_as_fallback"
          type="checkbox"
          defaultChecked={profile?.allow_as_fallback ?? false}
        />
        Eligible for authorized fallback
      </label>
      <p>
        Preferences use the category models below. Explicit task choices take precedence. A ceiling
        rejects requests without a bounded output.
      </p>
    </fieldset>
  )
}
