import type { ProviderQuotaObservation } from '../state/useProviderConfigurationState'

const shortWindowMs: Partial<Record<ProviderQuotaObservation['window'], number>> = {
  second: 1000,
  minute: 60_000,
  hour: 3_600_000,
}

export function quotaObservationExpired(quota: ProviderQuotaObservation, now: number) {
  if ([quota.resets_at, quota.valid_until].some(value => value && Date.parse(value) <= now)) return true
  const windowMs = shortWindowMs[quota.window]
  return quota.source === 'provider' && !quota.resets_at && Boolean(
    quota.observed_at && windowMs && now - Date.parse(quota.observed_at) >= windowMs,
  )
}
