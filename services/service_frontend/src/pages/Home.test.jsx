import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Home from './Home'

vi.mock('../utils/socket', () => ({ default: { on: vi.fn(() => () => {}), off: vi.fn() } }))
const auth = vi.hoisted(() => ({ value: {} }))
vi.mock('../utils/useAuth', () => ({ useAuth: () => auth.value }))
vi.mock('../utils/useUiPrefs', () => ({ useUiPrefs: () => ({ kanjiWisdom: false }) }))

const lamp = {
  mode: 'recommendation', rule_id: 'rec', subject_key: 'lamp', content: 'Turn off Hall lamp?', position: 0,
  data: { accept_label: 'Turn off', because: [], actions: [{ kind: 'device_control', device_id: 7, command: 'turn_off' }] },
}
const news = (n) => ({ mode: 'note', rule_id: `note${n}`, content: `News ${n}`, position: n })

let cards
let controlOk
let calls
let down
let spotify

const reports = () => calls.filter((call) => call.url.includes('card-interaction')).map((call) => call.body)
const reported = (action) => reports().filter((body) => body.action === action).map((body) => body.rule_id)
const commands = () => calls.filter((call) => call.url.includes('/control')).map((call) => call.body.command)

const answers = {
  '/api/situational-awareness': () => cards,
  '/api/users': () => [{ id: 1, name: 'alex', state: 'online' }, { id: 2, name: 'sam', state: 'offline' }],
  '/api/iot/devices': () => [
    { id: 7, name: 'Hall lamp', device_type: 'light', online: true, last_state: { state: 'on', attributes: {} } },
  ],
  '/api/environment': () => ({ temperature: -3, timezone: 'America/Toronto' }),
  '/api/calendar/events': () => ({ events: [] }),
  '/api/containers': () => [],
  '/api/iot/favorites': () => [],
  '/api/music/spotify/status': () => spotify,
}

const renderHome = async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const view = render(
    <QueryClientProvider client={client}><MemoryRouter><Home onSignIn={() => {}} /></MemoryRouter></QueryClientProvider>
  )
  await act(async () => { await vi.advanceTimersByTimeAsync(50) })
  return view
}
const click = async (name) => {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name }))
    await vi.advanceTimersByTimeAsync(20)
  })
}
const pass = (ms) => act(async () => { await vi.advanceTimersByTimeAsync(ms) })
const headline = () => screen.getByRole('heading', { level: 1 }).textContent

describe('Home', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.spyOn(console, 'error').mockImplementation(() => {})
    auth.value = { user: { id: 1, role: 'owner' }, isAuthenticated: true }
    cards = []
    calls = []
    controlOk = true
    down = false
    spotify = { is_playing: false, item: null, device: null, progress_ms: 0 }
    vi.stubGlobal('fetch', vi.fn(async (input, options = {}) => {
      const url = String(input)
      if (options.method === 'POST') {
        calls.push({ url, body: JSON.parse(options.body) })
        return { ok: controlOk || !url.includes('/control'), status: 200, json: async () => ({}) }
      }
      const path = Object.keys(answers).find((known) => url.endsWith(known))
      if (down || !path) return { ok: false, status: 503, json: async () => ({}) }
      return { ok: true, status: 200, json: async () => answers[path]() }
    }))
  })

  afterEach(() => {
    localStorage.clear()
    vi.useRealTimers()
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('is calm when nothing needs anybody, and lists who is home', async () => {
    await renderHome()
    expect(headline()).toBe('Nothing needs you right now.')
    expect(screen.getByText('It is −3° outside.')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: 'At home' })).getAllByRole('listitem')).toHaveLength(1)
  })

  it('reports as shown only the lines it draws, and the rest once they are opened', async () => {
    cards = [1, 2, 3, 4, 5, 6].map(news)
    await renderHome()
    expect(reported('shown')).toEqual(['note1', 'note2', 'note3', 'note4'])
    await click('Show 2 more')
    expect(reported('shown')).toEqual(['note1', 'note2', 'note3', 'note4', 'note5', 'note6'])
  })

  it('does what was accepted at once, but reports it only when it can no longer be undone', async () => {
    cards = [lamp]
    await renderHome()
    await click('Turn off')
    expect(commands()).toEqual(['turn_off'])
    expect(headline()).toBe('Hall lamp is off.')
    expect(reported('tapped')).toEqual([])
    await pass(10000)
    expect(reported('tapped')).toEqual(['rec'])
    expect(headline()).toBe('Nothing needs you right now.')
  })

  it('takes an answer back with the opposite command, and reports nothing', async () => {
    cards = [lamp]
    await renderHome()
    await click('Turn off')
    await click('Undo')
    expect(commands()).toEqual(['turn_off', 'turn_on'])
    expect(headline()).toBe('Turn off Hall lamp?')
    await pass(15000)
    expect(reported('tapped')).toEqual([])
  })

  it('lets the answer stand, and says so, when it cannot be undone', async () => {
    cards = [lamp]
    await renderHome()
    await click('Turn off')
    controlOk = false
    await click('Undo')
    expect(screen.getByRole('alert')).toHaveTextContent('I could not undo that.')
    await pass(10000)
    expect(reported('tapped')).toEqual(['rec'])
  })

  it('keeps the question when the house did not listen', async () => {
    cards = [lamp]
    controlOk = false
    await renderHome()
    await click('Turn off')
    expect(headline()).toBe('Turn off Hall lamp?')
    expect(screen.getByRole('alert')).toHaveTextContent('That did not work.')
  })

  it('reports an answer that is still held when the page is left', async () => {
    cards = [lamp]
    const { unmount } = await renderHome()
    await click('Leave it')
    expect(reported('dismissed')).toEqual([])
    unmount()
    expect(reported('dismissed')).toEqual(['rec'])
    await pass(15000)
    expect(reported('dismissed')).toEqual(['rec'])
    expect(commands()).toEqual([])
  })

  it('asks why a card was not useful and passes the reason on', async () => {
    cards = [news(1)]
    await renderHome()
    await click('Options for: News 1.')
    await click('Not useful')
    await click('Wrong time')
    expect(reports()).toContainEqual(expect.objectContaining({ action: 'not_useful', detail: 'wrong_time' }))
    expect(screen.queryByText('News 1.')).not.toBeInTheDocument()
  })

  it('offers no answers, no switches and reports nothing on a shared screen', async () => {
    localStorage.setItem('alfr3d.sharedScreen', 'true')
    cards = [lamp, news(1)]
    await renderHome()
    expect(headline()).toBe('Hall lamp is still on.')
    expect(screen.getByText('Answer from your own phone.')).toBeInTheDocument()
    expect(screen.queryAllByRole('button')).toEqual([])
    expect(screen.queryAllByRole('switch')).toEqual([])
    expect(reports()).toEqual([])
  })

  it('offers signing in on a screen nobody has signed in to', async () => {
    auth.value = { user: null, isAuthenticated: false }
    cards = [lamp]
    await renderHome()
    expect(screen.getAllByRole('button').map((button) => button.textContent)).toEqual(['sign in here'])
  })

  it('says so when the house cannot be reached', async () => {
    down = true
    await renderHome()
    expect(headline()).toBe('I can’t reach the house right now.')
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  })

  it('switches a light, and puts the switch back when that fails', async () => {
    await renderHome()
    const lampSwitch = () => screen.getByRole('switch', { name: 'Hall lamp' })
    expect(lampSwitch()).toHaveAttribute('aria-checked', 'true')
    await act(async () => { fireEvent.click(lampSwitch()); await vi.advanceTimersByTimeAsync(20) })
    expect(commands()).toEqual(['turn_off'])
    expect(lampSwitch()).toHaveAttribute('aria-checked', 'false')
    controlOk = false
    await act(async () => { fireEvent.click(lampSwitch()); await vi.advanceTimersByTimeAsync(20) })
    expect(lampSwitch()).toHaveAttribute('aria-checked', 'false')
    expect(screen.getByRole('alert')).toBeInTheDocument()
  })

  it('gives a guest no switches', async () => {
    auth.value = { user: { id: 3, role: 'guest' }, isAuthenticated: true }
    await renderHome()
    expect(screen.queryByRole('switch')).not.toBeInTheDocument()
  })

  describe('while music plays', () => {
    const song = { id: 't1', name: 'Song One', artists: ['Artist A'], album: 'Album One', album_art: 'http://img/a.jpg', duration_ms: 180000 }
    const pressed = () => calls.filter((call) => call.url.includes('/spotify/')).map((call) => call.url.split('/spotify/')[1])

    beforeEach(() => {
      spotify = { is_playing: true, item: song, device: { id: 'd1', name: 'Kitchen speaker' }, progress_ms: 5000 }
    })

    it('shows the art, the waveform and the controls, and nothing once it stops elsewhere', async () => {
      await renderHome()
      expect(screen.getByRole('img', { name: 'Album One' })).toHaveAttribute('src', 'http://img/a.jpg')
      expect(screen.getByRole('img', { name: 'Audio visualizer' })).toBeInTheDocument()
      expect(screen.getByText('Now Playing on Kitchen speaker')).toBeInTheDocument()
      await click('Next')
      expect(pressed()).toEqual(['next'])
      spotify = { is_playing: false, item: null, device: null, progress_ms: 0 }
      await pass(3000)
      expect(screen.queryByText('Song One')).not.toBeInTheDocument()
    })

    it('keeps the pane after a pause made here, so that it can be played again', async () => {
      await renderHome()
      spotify = { ...spotify, is_playing: false }
      await click('Pause')
      await pass(3000)
      expect(screen.getByText('Song One')).toBeInTheDocument()
      spotify = { ...spotify, is_playing: true }
      await click('Play')
      expect(pressed()).toEqual(['pause', 'play'])
      expect(screen.getByRole('button', { name: 'Pause' })).toBeInTheDocument()
    })

    it('tells Spotify only where the position was let go', async () => {
      await renderHome()
      const position = screen.getByRole('slider', { name: 'Position in the track' })
      fireEvent.change(position, { target: { value: '60000' } })
      fireEvent.change(position, { target: { value: '90000' } })
      await act(async () => { fireEvent.pointerUp(position); await vi.advanceTimersByTimeAsync(20) })
      expect(pressed()).toEqual(['seek'])
      expect(calls.at(-1).body).toEqual({ position_ms: 90000, device_id: 'd1' })
    })

    it('gives a guest and a shared screen the music without its controls', async () => {
      auth.value = { user: { id: 3, role: 'guest' }, isAuthenticated: true }
      const { unmount } = await renderHome()
      expect(screen.getByText('Song One')).toBeInTheDocument()
      expect(screen.queryByRole('slider')).not.toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Pause' })).not.toBeInTheDocument()
      unmount()
      auth.value = { user: { id: 1, role: 'owner' }, isAuthenticated: true }
      localStorage.setItem('alfr3d.sharedScreen', 'true')
      await renderHome()
      expect(screen.getByText('Song One')).toBeInTheDocument()
      expect(screen.queryAllByRole('button')).toEqual([])
    })
  })
})
