import type { SystemStatus } from '../types/contracts'

// The API substitutes zeros when the database probe fails. Outbox reads
// require a reachable store. Lease and worker counts also need the schema.
export function measuredOutbox(system: SystemStatus | null | undefined) {
  if (system?.databaseHealthy !== true) return null
  const counts = [system.outboxPendingCount, system.outboxExhaustedCount]
  return counts.every(value => Number.isSafeInteger(value) && value >= 0) ? system : null
}
