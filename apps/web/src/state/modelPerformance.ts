import type { ManualModelTestSummary } from './screeningBenchmark'

export function manualModelPerformance(runs: readonly ManualModelTestSummary[], model: string) {
  const matching = runs.filter(run => run.model === model)
  const latest = [...matching].sort((a, b) => Date.parse(b.started_at) - Date.parse(a.started_at))
  const completed = matching.filter(run => run.status === 'completed')
  const samples = completed.flatMap(({ measurement }) => {
    const latency = measurement?.latency_ms
    return latency != null && Number.isFinite(latency) && latency >= 0 ? [latency] : []
  }).sort((a, b) => a - b)
  const exactOutput = completed.flatMap(({ measurement }) => {
    if (measurement?.usage_quality !== 'exact' || measurement.output_tokens == null
      || !Number.isFinite(measurement.output_tokens) || measurement.output_tokens < 0
      || !Number.isFinite(measurement.latency_ms) || measurement.latency_ms <= 0) return []
    return [measurement]
  })
  const totalLatency = exactOutput.reduce((total, sample) => total + sample.latency_ms, 0)
  const totalOutput = exactOutput.reduce((total, sample) => total + (sample.output_tokens ?? 0), 0)
  const midpoint = Math.floor(samples.length / 2)
  const median = samples.length === 0 ? null : samples.length % 2
    ? samples[midpoint]!
    : (samples[midpoint - 1]! + samples[midpoint]!) / 2
  return {
    latest,
    completed: completed.length,
    failed: matching.filter(run => run.status === 'failed').length,
    interrupted: matching.filter(run => run.status === 'interrupted').length,
    running: matching.filter(run => run.status === 'running').length,
    sampleCount: samples.length,
    median,
    throughputSamples: exactOutput.length,
    outputPerSecond: totalLatency > 0 ? totalOutput * 1000 / totalLatency : null,
    p95: samples.length >= 20 ? samples[Math.ceil(samples.length * 0.95) - 1]! : null,
  }
}
