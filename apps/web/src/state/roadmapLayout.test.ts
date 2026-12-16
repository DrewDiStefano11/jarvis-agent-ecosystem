import { describe, expect, it } from 'vitest'
import { tasks as sampleTasks, agents as sampleAgents } from '../api/sampleRecords'
import type { Approval, Artifact, Task } from '../types/contracts'
import { buildRoadmapModel, computeRoadmapLayout, getRelatedNodeIds } from './roadmapLayout'

const baseTask = sampleTasks[0]!

function makeTask(id: string, patch: Partial<Task> = {}): Task {
  return {
    ...baseTask,
    id,
    title: `Milestone ${id}`,
    parentTaskId: null,
    childTaskIds: [],
    dependencies: [],
    blockedBy: [],
    approvalIds: [],
    artifactIds: [],
    assignedAgentIds: ['jarvis'],
    status: 'queued',
    progress: 0,
    error: null,
    completedAt: null,
    updatedAt: '2026-12-15T10:00:00Z',
    ...patch,
  }
}

describe('roadmapLayout engine', () => {
  it('classifies milestone states accurately and extracts only real dependencies/hierarchy without inventing links', () => {
    const t1 = makeTask('t1', { status: 'completed', progress: 100, completedAt: '2026-12-14T12:00:00Z' })
    const t2 = makeTask('t2', { status: 'in_progress', progress: 64, dependencies: [{ taskId: 't1', type: 'finish_to_start' }] })
    const t3 = makeTask('t3', { status: 'failed', progress: 30, blockedBy: ['t2'], error: { code: 'ERR', message: 'Sync failed' } })
    const t4 = makeTask('t4', { status: 'under_review', progress: 92, parentTaskId: 't2' })
    const t5 = makeTask('t5', { status: 'cancelled', progress: Number.NaN as unknown as number })

    const approvals: Approval[] = [{
      id: 'app-1',
      taskId: 't4',
      requestedByAgentId: 'jarvis',
      actionType: 'publish',
      title: 'Publish deliverable',
      description: 'Review deliverable',
      reason: 'Gate',
      riskLevel: 'yellow',
      affectedResources: [],
      exactActionPreview: 'publish',
      expectedOutcome: 'published',
      reversalMethod: 'revert',
      expiresAt: '2026-12-20T00:00:00Z',
      status: 'pending',
      reviewedBy: null,
      reviewedAt: null,
      decisionNote: null,
      createdAt: '2026-12-15T09:00:00Z',
    }]
    const artifacts: Artifact[] = [{
      id: 'art-1',
      taskId: 't1',
      name: 'Report.md',
      type: 'markdown',
      summary: 'Summary',
      simulatedPath: 'out/Report.md',
      createdAt: '2026-12-14T12:00:00Z',
    }]

    const { nodes, edges } = buildRoadmapModel([t1, t2, t3, t4, t5], sampleAgents, approvals, artifacts)
    const byId = new Map(nodes.map(n => [n.id, n]))

    expect(byId.get('t1')?.milestoneState).toBe('completed')
    expect(byId.get('t1')?.artifactCount).toBe(1)
    expect(byId.get('t2')?.milestoneState).toBe('active')
    expect(byId.get('t3')?.milestoneState).toBe('blocked')
    expect(byId.get('t3')?.blockedReason).toBe('Sync failed')
    expect(byId.get('t4')?.milestoneState).toBe('review')
    expect(byId.get('t5')?.milestoneState).toBe('unknown')
    expect(byId.get('t5')?.progress).toBeNull()

    expect(edges).toHaveLength(3)
    const rel = getRelatedNodeIds('t2', edges)
    expect(rel.upstream.has('t1')).toBe(true)
    expect(rel.downstream.has('t3')).toBe(true)
    expect(rel.downstream.has('t4')).toBe(true)
  })

  it('produces zero fabricated edges when tasks are independent', () => {
    const tasks = [makeTask('a', { status: 'in_progress', progress: 50 }), makeTask('b', { status: 'completed', progress: 100 })]
    const { edges } = buildRoadmapModel(tasks, sampleAgents, [], [])
    expect(edges).toHaveLength(0)
  })

  it('utilizes container width and height cleanly without overlap across small and large milestone counts', () => {
    for (const count of [2, 4, 6, 10]) {
      const tasks = Array.from({ length: count }, (_, i) =>
        makeTask(`m-${i}`, {
          status: i % 4 === 0 ? 'completed' : i % 4 === 1 ? 'in_progress' : i % 4 === 2 ? 'under_review' : 'queued',
          progress: i % 4 === 0 ? 100 : 45,
          dependencies: i > 0 ? [{ taskId: `m-${i - 1}`, type: 'blocks' }] : [],
        }),
      )
      const { nodes, edges } = buildRoadmapModel(tasks, sampleAgents, [], [])
      const layout = computeRoadmapLayout(nodes, edges, 820, 440)

      expect(layout.nodes).toHaveLength(count)
      // Check bounds and non-overlap for every pair of nodes
      for (let i = 0; i < layout.nodes.length; i++) {
        const a = layout.nodes[i]!
        expect(a.x).toBeGreaterThanOrEqual(0)
        expect(a.y).toBeGreaterThanOrEqual(0)
        expect(a.x + a.w).toBeLessThanOrEqual(layout.canvasWidth)
        expect(a.y + a.h).toBeLessThanOrEqual(layout.canvasHeight)
        for (let j = i + 1; j < layout.nodes.length; j++) {
          const b = layout.nodes[j]!
          const overlapX = a.x < b.x + b.w && a.x + a.w > b.x
          const overlapY = a.y < b.y + b.h && a.y + a.h > b.y
          expect(overlapX && overlapY).toBe(false)
        }
      }

      const maxRight = Math.max(...layout.nodes.map(n => n.x + n.w))
      const minLeft = Math.min(...layout.nodes.map(n => n.x))
      const widthSpanRatio = (maxRight - minLeft) / layout.canvasWidth
      expect(widthSpanRatio).toBeGreaterThan(0.65)
    }
  })

  it('keeps empty layout valid without crashing', () => {
    const layout = computeRoadmapLayout([], [], 700, 400)
    expect(layout.nodes).toHaveLength(0)
    expect(layout.stages).toHaveLength(4)
    expect(layout.needsPanZoom).toBe(false)
  })
})
