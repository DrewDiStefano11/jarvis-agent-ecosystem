import { useState } from 'react'
import { maxFavorites, useModelPreferences } from '../state/modelPreferences'
import { manualModelPerformance } from '../state/modelPerformance'
import type { ManualModelTestSummary } from '../state/screeningBenchmark'
import type { ProviderMetadata, ProviderProfile } from '../state/useProviderConfigurationState'

export function ProviderModelDetails({ operator, profile, catalog, runs }: {
  operator: string
  profile: ProviderProfile
  catalog?: ProviderMetadata | null
  runs: ManualModelTestSummary[]
}) {
  const { preferences, update } = useModelPreferences(operator, profile.provider_name, profile.integration)
  const [temporaryModel, setTemporaryModel] = useState('')
  const [storageError, setStorageError] = useState(false)
  const observedCatalog = catalog?.provider_name === profile.provider_name ? catalog : null
  const current = observedCatalog?.profile_revision === profile.revision
    && observedCatalog.state === 'catalog_confirmed' ? observedCatalog : null
  const profileRuns = runs.filter(run => run.provider_name === profile.provider_name
    && run.integration === profile.integration)
  const configured = new Set([profile.selected_model, ...Object.values(profile.model_assignments ?? {})].filter(Boolean))
  const known = [...new Set([
    ...configured, ...(observedCatalog?.models ?? []), ...profileRuns.map(run => run.model), ...preferences.favorites,
  ])].filter(model => model.length > 0 && model.length <= 200)
  known.sort((a, b) => {
    const favoritesOrder = preferences.favoritesFirst
      ? Number(preferences.favorites.includes(b)) - Number(preferences.favorites.includes(a))
      : 0
    return favoritesOrder || a.localeCompare(b)
  })
  const preferred = temporaryModel || preferences.inspectedModel
  const selection = known.includes(preferred) ? preferred
    : known.includes(profile.selected_model) ? profile.selected_model : known[0]
  if (!selection) return <p>No model identifiers recorded.</p>

  const favorite = preferences.favorites.includes(selection)
  const performance = manualModelPerformance(profileRuns, selection)
  const checkedModel = current && selection === profile.selected_model ? current.exact_model_available : null
  const catalogState = checkedModel === true || current?.models.includes(selection)
    ? 'Listed in the saved catalog'
    : checkedModel === false ? 'Absent at the last catalog check' : 'No matching catalog observation'

  return <section className="res-provider-model-details" aria-label="Model details">
    <label>Inspect model <select value={selection} onChange={event => {
      const model = event.target.value
      const saved = operator ? update(previous => ({ ...previous, inspectedModel: model })) : false
      setTemporaryModel(saved ? '' : model)
      setStorageError(Boolean(operator) && !saved)
    }}>{known.map(model => <option key={model} value={model}>
      {preferences.favorites.includes(model) ? '★ ' : ''}{model}
    </option>)}</select></label>
    {operator && <>
      <button className="res-provider-secondary" type="button" aria-pressed={favorite}
        disabled={!favorite && preferences.favorites.length >= maxFavorites}
        onClick={() => setStorageError(!update(previous => {
          const favorites = previous.favorites.includes(selection)
            ? previous.favorites.filter(model => model !== selection)
            : previous.favorites.length < maxFavorites ? [...previous.favorites, selection] : previous.favorites
          return { ...previous, favorites }
        }))}>Favorite model</button>
      <label><input type="checkbox" checked={preferences.favoritesFirst} onChange={event => {
        const favoritesFirst = event.target.checked
        setStorageError(!update(previous => ({ ...previous, favoritesFirst })))
      }} /> Show favorites first</label>
      {storageError && <p role="alert">Model preferences could not be saved in this browser.</p>}
    </>}
    <p>{catalogState}{configured.has(selection) ? ' · Configured' : ''}</p>
    <h4>Manual inference evidence</h4>
    <p>{performance.latest.length
      ? `${performance.completed} completed · ${performance.failed} failed · ${performance.interrupted} interrupted · ${performance.running} running`
      : 'No saved manual measurements for this model.'}</p>
    <p>{performance.median == null ? 'Successful-request latency unavailable'
      : `Median ${Math.round(performance.median)} ms across ${performance.sampleCount} successful measurement${performance.sampleCount === 1 ? '' : 's'}`}
      {performance.p95 != null && ` · p95 ${Math.round(performance.p95)} ms`}</p>
    {performance.outputPerSecond != null && <p>
      {performance.outputPerSecond.toLocaleString(undefined, { maximumFractionDigits: 1 })} reported output tokens/s across {performance.throughputSamples} successful {performance.throughputSamples === 1 ? 'request' : 'requests'}
    </p>}
    {performance.latest.length > 0 && <ol>{performance.latest.slice(0, 5).map(run => <li key={run.run_id}>
      <time dateTime={run.started_at}>{new Date(run.started_at).toLocaleString()}</time> · {run.status}
      {run.measurement && <> · {Math.round(run.measurement.latency_ms)} ms
        {' · '}{run.measurement.input_tokens ?? 'Unavailable'} input / {run.measurement.output_tokens ?? 'unavailable'} output
        {' · '}{run.measurement.usage_quality.replaceAll('_', ' ')}</>}
      {run.measurement?.error_category && ` · ${run.measurement.error_category.replaceAll('_', ' ')}`}
    </li>)}</ol>}
  </section>
}
