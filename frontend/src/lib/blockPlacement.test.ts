import { describe, expect, it } from 'vitest'
import type { TimeBlock } from './api'
import { intervalOnDay } from './blockInterval'
import { nearestBlockStart, blockRangeAvailable, movePlacement } from './blockPlacement'

const block = (start_minute: number, end_minute: number) => ({ start_minute, end_minute })

describe('nearest Block placement', () => {
  it('chooses the closest start with later ties, preserving valid starts', () => {
    const occupied = [block(600, 630)]
    expect(nearestBlockStart(occupied, 600, 30, 480, 1200)).toBe(630)
    expect(nearestBlockStart(occupied, 590, 30, 480, 1200)).toBe(570)
    expect(nearestBlockStart(occupied, 547, 30, 480, 1200)).toBe(547)
  })
  it('finds a fitting gap beyond the former 30 minute limit', () => {
    expect(nearestBlockStart([block(480, 630)], 600, 30, 480, 1200)).toBe(630)
    expect(nearestBlockStart([block(480, 631)], 600, 30, 480, 1200)).toBe(631)
    expect(nearestBlockStart([block(600, 1200)], 600, 30, 480, 1200)).toBe(570)
    expect(nearestBlockStart([block(599, 1200)], 600, 30, 480, 1200)).toBe(569)
  })
  it('fits exact minute boundaries without shortening the block', () => {
    const occupied = [block(632, 1200), block(480, 602), block(490, 590)]
    expect(nearestBlockStart(occupied, 600, 30, 480, 1200)).toBe(602)
    expect(nearestBlockStart(occupied, 600, 60, 480, 1200)).toBeNull()
  })
  it('searches inside the configured range and respects full duration', () => {
    expect(nearestBlockStart([block(480, 1200)], 600, 30, 480, 1200)).toBeNull()
    expect(nearestBlockStart([], 1200, 60, 480, 1200)).toBe(1140)
    expect(nearestBlockStart([], 1170, 60, 480, 1200)).toBe(1140)
    expect(nearestBlockStart([], 440, 30, 480, 1200)).toBe(480)
  })
})


describe('short Actual Block placement', () => {
  it('preserves short recorded durations and validates exact boundaries', () => {
    expect(nearestBlockStart([block(540, 557)], 550, 1, 480, 720, 1)).toBe(557)
    expect(blockRangeAvailable([block(540, 557)], 557, 558, 480, 720, 1)).toBe(true)
    expect(blockRangeAvailable([], 710, 730, 480, 720, 1)).toBe(false)
  })
})

describe('overnight move placement', () => {
  const day = { date: '2026-06-01', timezone: 'UTC' }
  const plan: TimeBlock = {
    id: 1, lane: 'planned', task_type_id: 1, task_type: { id: 1, name: 'Reading', created_at: '', updated_at: '' },
    note: null, created_at: '', updated_at: '', start_minute: 0, end_minute: 45, duration_minutes: 135,
    start_at: '2026-05-31T22:30:00.000002Z', end_at: '2026-06-01T00:45:00.000002Z',
  }

  it('fits the entire block before an obstacle, keeping the nearest safe whole-minute shift', () => {
    const neighbor = { ...block(90, 110), start_at: '2026-06-01T01:30:00.000001Z' }
    expect(movePlacement(intervalOnDay(day, plan), plan, 60, [neighbor], 0, 1440)).toEqual({
      start: 0, end: 89,
      interval: { start_at: '2026-05-31T23:14:00.000002Z', end_at: '2026-06-01T01:29:00.000002Z' },
    })
  })

  it('does not fall back to the visible 45 minutes when both instants are missing', () => {
    const incomplete = { ...plan, start_at: null, end_at: null }
    expect(movePlacement(undefined, incomplete, 60, [], 0, 1440)).toEqual({
      start: 0, end: 45, error: expect.stringContaining('full block times'),
    })
  })

  it('rejects an ambiguous landing across the clock change on the other date', () => {
    const first = { date: '2026-10-31', timezone: 'America/New_York' }
    const saved = { ...plan, start_minute: 1350, end_minute: 1440,
      start_at: '2026-11-01T02:30:00Z', end_at: '2026-11-01T04:45:00Z' }
    expect(movePlacement(intervalOnDay(first, saved), saved, 30, [], 0, 1440)).toEqual({
      start: 1350, end: 1440, error: expect.stringContaining('clock change'),
    })
  })
})
