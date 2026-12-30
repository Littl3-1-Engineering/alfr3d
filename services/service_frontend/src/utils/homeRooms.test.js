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

  it('reads ESPHome devices, whose state is an object rather than a word', () => {
    // What common/esphome_utils.py stores for everything but sensors: aioesphomeapi's own state.
    const esphome = (id, type, state) => device(id, type, state && { key: id, device_id: 0, ...state })
    const { lines } = houseLines([
      esphome(1, 'light', { state: true, brightness: 1 }),
      esphome(2, 'switch', { state: false }),
      esphome(3, 'lock', { state: 1 }),
      esphome(4, 'cover', { position: 0 }),
      esphome(5, 'cover', { position: 0.4 }),
      esphome(6, 'climate', { mode: 3, current_temperature: 20.6, target_temperature: 22 }),
      esphome(7, 'fan', null),
    ], [], 10)
    const text = Object.fromEntries(lines.map((line) => [line.key.split(':')[1], line.text]))
    expect(text).toEqual({ 1: 'On', 2: 'Off', 3: 'Locked', 4: 'Closed', 5: 'Open', 6: '21°, set to 22°', 7: 'Unknown' })
    expect(lines.find((line) => line.key === 'device:1').on).toBe(true)
  })

  it('names an ESPHome lock and counts its lights in a room', () => {
    const { lines } = houseLines([
      device(1, 'lock', { state: 2 }, { room: 'Hall' }), device(2, 'light', { state: true }, { room: 'Hall' }),
    ])
    expect(lines[0]).toMatchObject({ text: 'Unlocked, 1 light on', on: true })
  })

  it('never breaks the page over a state it does not know', () => {
    const odd = [7, true, [], {}, { state: { deep: 1 } }, ''].map((state, i) => device(i, 'switch', state))
    expect(() => houseLines([...odd, { ...device(9, 'switch'), last_state: null }], [], 20)).not.toThrow()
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
