// Reserved IDs from services/seed.py and simulator/engine.py. Operator
// submissions receive generated IDs; titles and completion state grant no provenance.
const seededGoals = new Set([
  'task-completed', 'task-demo', 'task-queued', 'task-failed',
  'task-demo-research', 'task-demo-artifacts',
])

export function isSeededGoal(taskId: string): boolean {
  return seededGoals.has(taskId)
}
