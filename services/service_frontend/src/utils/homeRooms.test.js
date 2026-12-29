import { describe, it, expect } from 'vitest'
import { houseLines, systemSentence } from './homeRooms'

const device = (id, type, state, extra = {}) => ({
  id, name: `Device ${id}`, device_type: type, online: true, last_state: { state, attributes: {} }, ...extra,
})

describe('houseLines', () => {
  it('has one line per room, whose switch works its reachable lights only', () => {
    const { lines } = houseLines([
      device(1, 'light', 'on', { room: 'Hall' }),
      device(2, 'light', 'off', { room: 'Hall' }),
      device(3, 'light', 'on', { room: 'Hall', online: false }),
      device(4, 'lock', 'locked', { room: 'Hall' }),
    ])
    expect(lines).toHaveLength(1)
    expect(lines[0]).toMatchObject({ name: 'Hall', text: 'Locked, 1 light on', targets: [1, 2], on: true })
  })

  it('lists devices that have no room, favourites first, and says how many are left out', () => {
    const { lines, hidden } = houseLines(
      [device(1, 'light', 'off'), device(2, 'light', 'on'), device(3, 'switch', 'off'), device(4, 'sensor', '3')], [3], 2,
    )
    expect(lines.map((line) => line.name)).toEqual(['Device 3', 'Device 2'])
    expect(hidden).toBe(1)
  })

  it('gives no switch to a lock or to something out of reach', () => {
    const { lines } = houseLines([device(1, 'lock', 'locked'), device(2, 'light', 'on', { online: false })])
    expect(lines.map((line) => line.targets)).toEqual([[], []])
    expect(lines[1]).toMatchObject({ text: 'Not reachable', on: false })
  })

  it('copes with no devices', () => {
    expect(houseLines(undefined)).toEqual({ lines: [], hidden: 0 })
  })
})

describe('systemSentence', () => {
  it('claims nothing when it was told nothing', () => {
    expect(systemSentence(undefined)).toBe('')
    expect(systemSentence([])).toBe('')
  })
})
