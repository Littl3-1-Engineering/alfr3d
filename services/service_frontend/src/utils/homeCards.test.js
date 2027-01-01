import { describe, it, expect } from 'vitest'
import { calmDetail, composeHome, degrees, describeCards, hourOfDay, replyTo } from './homeCards'

const now = new Date('2026-12-29T12:40:00Z') // 07:40 in Toronto
const timezone = 'America/Toronto'
const inMinutes = (minutes) => new Date(now.getTime() + minutes * 60000).toISOString()

const lamp = {
  mode: 'recommendation', rule_id: 'rec', subject_key: 'lamp', content: 'Turn off Hall lamp?', priority: 4,
  data: {
    accept_label: 'Turn off', because: ['Hall lamp: off by 8 on 9 of 10 weekdays'],
    actions: [{ kind: 'device_control', device_id: 7, command: 'turn_off' }],
  },
}
const drive = (minutes) => ({
  mode: 'travel', rule_id: 'travel', content: 'Leave by 08:10 for the dentist', priority: 2,
  data: { leave_by: inMinutes(minutes), duration_minutes: 22 },
})

const describe_ = (cards, options = {}) =>
  describeCards(cards, { now, timezone, events: [], users: [], answerable: () => true, ...options })

describe('describeCards', () => {
  it('names what is still on, but never more than a sentence holds', () => {
    const title = (...names) => describe_([
      { mode: 'empty_house_still_on', content: 'x', data: { smarthome_device_names: names } },
    ])[0].title
    expect(title('Lamp')).toBe('Lamp is still on.')
    expect(title('Lamp', 'Fan')).toBe('Lamp and Fan are still on.')
    expect(title('Lamp', 'Fan', 'Heater')).toBe('Lamp, Fan and Heater are still on.')
    expect(title('Lamp', 'Fan', 'Heater', 'Radio')).toBe('Lamp, Fan and 2 more are still on.')
  })

  it('says when to leave, how long is left and how far it is', () => {
    const [item] = describe_([drive(30)])
    expect(item.title).toBe('Leave by 8:10 for the dentist.')
    expect(item.detail).toBe('You have 30 minutes. It is about 22 minutes by car.')
    expect(item.needsYou).toBe(true)
  })

  it('leaves a drive that is hours away as a line, with AM or PM', () => {
    const [item] = describe_([drive(360)])
    expect(item.needsYou).toBe(false)
    expect(item.title).toMatch(/1:40\s?PM/i)
  })

  it('links the route only when the event has an address, and escapes it', () => {
    expect(describe_([drive(30)])[0].link).toBeNull()
    const events = [{ title: 'the dentist', address: '1 A&B St', start_time: inMinutes(60) }]
    expect(describe_([drive(30)], { events })[0].link.href).toContain('destination=1%20A%26B%20St')
  })

  it('does not also list the event a drive is for', () => {
    const event = { mode: 'event', rule_id: 'event', content: 'x', data: { title: 'dentist', start_time: inMinutes(60) } }
    expect(describe_([drive(30), event])).toHaveLength(1)
  })

  it('puts urgent cards first, then keeps the order the backend chose', () => {
    const items = describe_([
      { mode: 'a', content: 'second', position: 1 },
      { mode: 'b', content: 'first', position: 0 },
      { mode: 'c', content: 'urgent', position: 5, urgent: true },
    ])
    expect(items.map((item) => item.title)).toEqual(['Urgent.', 'First.', 'Second.'])
  })

  it('leaves out what the page shows another way', () => {
    expect(describe_([
      { mode: 'time', content: '07:40' }, { mode: 'weather', content: 'cold' },
      { mode: 'music', rule_id: 'now_playing', content: 'song' }, { mode: 'household_composition', content: '2 home' },
    ])).toEqual([])
  })

  it('states a fact instead of asking on a screen that cannot answer', () => {
    const [item] = describe_([lamp], { answerable: () => false })
    expect(item).toMatchObject({ title: 'Hall lamp is still on.', answerElsewhere: true, canAccept: false })
  })

  it('says only something kind about a guest on a screen that cannot answer', () => {
    const card = { mode: 'guest_overstay_advisory', content: 'x', entity_name: 'jo', data: { days_continuous: 15.2 } }
    const [item] = describe_([card], { answerable: () => false })
    expect(item).toMatchObject({ title: 'Jo has been with us 15 days.', detail: '', link: null })
  })

  it('never links a call to anything but https', () => {
    const card = { mode: 'focus_needed', content: 'x', data: { title: 'standup', start_time: inMinutes(3) } }
    expect(describe_([{ ...card, conference_uri: 'javascript:alert(1)' }])[0].link).toBeNull()
    expect(describe_([{ ...card, conference_uri: 'https://meet.example/a' }])[0].link.href).toBe('https://meet.example/a')
  })

  it('falls back to a card\'s own words for a kind it does not know, or one missing its facts', () => {
    expect(describe_([{ mode: 'new_kind', content: 'something happened — look' }])[0])
      .toMatchObject({ title: 'Something happened.', detail: 'Look.', needsYou: false })
    expect(describe_([{ mode: 'travel', content: 'leave soon' }])[0].title).toBe('Leave soon.')
  })
})

describe('composeHome', () => {
  it('leads with the first thing that needs somebody, and with nothing when nothing does', () => {
    const items = describe_([{ mode: 'x', content: 'fyi', position: 0 }, { ...lamp, position: 1 }])
    expect(composeHome(items).lead.title).toBe('Turn off Hall lamp?')
    expect(composeHome(items).rows.map((row) => row.title)).toEqual(['Fyi.'])
    expect(composeHome(items.slice(0, 1)).lead).toBeNull()
  })
})

describe('the small words', () => {
  it('names the next thing today, else the weather, else nothing', () => {
    const events = [{ title: 'lunch', start_time: inMinutes(290) }, { title: 'past', start_time: inMinutes(-5) }]
    expect(calmDetail({ events, now, timezone })).toMatch(/^Next is lunch at 12:30\s?PM\.$/i)
    expect(calmDetail({ events: [], now, timezone, weather: { temperature: -3.2, description: 'snow' } }))
      .toBe('It is −3° outside, snow.')
    expect(calmDetail({ events: [], now, timezone })).toBe('')
  })

  it('does not invent a reading', () => {
    expect([degrees(null), degrees(''), degrees('unknown'), degrees(0), degrees(-0.2)]).toEqual(['', '', '', '0°', '0°'])
  })

  it('reads the hour on the house\'s clock and survives an unknown zone', () => {
    expect(hourOfDay(now, timezone)).toBeCloseTo(7.667, 2)
    expect(() => hourOfDay(now, 'Not/AZone')).not.toThrow()
  })

  it('says what an answer did', () => {
    expect(replyTo({ card: lamp, action: 'tapped' })).toBe('Hall lamp is off.')
    expect(replyTo({ card: lamp, action: 'dismissed' })).toBe('I will leave Hall lamp as it is.')
  })
})
