import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import VoiceSettings from './VoiceSettings'
import { apiFetch } from '../utils/apiClient'

vi.mock('../utils/apiClient', () => ({ apiFetch: vi.fn() }))
vi.mock('../utils/useAuth', () => ({ useAuth: () => ({ isAuthenticated: true }) }))

const CONFIG = {
  provider: 'alfred',
  voices: { alfred: 'bm_lewis' },
  built_in_voices: [
    { id: 'bm_lewis', name: 'Lewis', gender: 'male' },
    { id: 'bf_emma', name: 'Emma', gender: 'female' },
  ],
  elevenlabs_model: 'eleven_flash_v2_5',
  elevenlabs_models: [{ id: 'eleven_flash_v2_5', name: 'Flash' }, { id: 'eleven_v3', name: 'Version 3' }],
  keys_set: [],
  monthly_limit: 100000,
  used_this_month: 0,
  problem: null,
}
const CONNECTED = { ...CONFIG, provider: 'elevenlabs', voices: { ...CONFIG.voices, elevenlabs: 'v1' }, keys_set: ['elevenlabs'] }

const answer = (data, status = 200) => Promise.resolve({ ok: status < 400, status, json: async () => data })

// Each route is a function so a test can say what one call answers.
const serve = (routes) => apiFetch.mockImplementation((url, { method = 'GET' } = {}) =>
  routes[`${method} ${url.split('/api/voice/')[1]}`]())

const sent = (method) => apiFetch.mock.calls.find(([, options]) => options?.method === method)

const open = async () => {
  render(<VoiceSettings />)
  await screen.findByLabelText('Speak with')
}

describe('VoiceSettings', () => {
  beforeEach(() => { apiFetch.mockReset() })

  it('saves a female voice from the free list', async () => {
    serve({ 'GET config': () => answer(CONFIG), 'PUT config': () => answer({ ...CONFIG, voices: { alfred: 'bf_emma' } }) })
    await open()
    fireEvent.change(screen.getByLabelText('Which voice'), { target: { value: 'bf_emma' } })
    expect(screen.getByRole('button', { name: 'Hear it' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Save voice' }))
    await screen.findByText('Saved.')
    expect(JSON.parse(sent('PUT')[1].body)).toEqual({ provider: 'alfred', voice: 'bf_emma' })
    expect(screen.getByRole('button', { name: 'Hear it' })).toBeEnabled()
  })

  it('asks for a key only for paid voices, then offers that account\'s voices', async () => {
    serve({
      'GET config': () => answer(CONFIG),
      'PUT config': () => answer(CONNECTED),
      'GET elevenlabs/voices': () => answer([{ id: 'v1', name: 'Bertie', gender: 'male', accent: 'british' }]),
    })
    await open()
    expect(screen.queryByLabelText('API key')).toBeNull()
    fireEvent.change(screen.getByLabelText('Speak with'), { target: { value: 'elevenlabs' } })
    expect(screen.getByRole('button', { name: 'Save voice' })).toBeDisabled()
    fireEvent.change(screen.getByLabelText('API key'), { target: { value: ' my-key ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save voice' }))
    await screen.findByText('Bertie (british, male)')
    expect(JSON.parse(sent('PUT')[1].body).api_key).toBe('my-key')
    expect(screen.getByLabelText('API key')).toHaveValue('')
  })

  it('shows why a key was refused and keeps what was typed', async () => {
    serve({ 'GET config': () => answer(CONFIG), 'PUT config': () => answer({ detail: 'Google didn\'t accept the key.' }, 400) })
    await open()
    fireEvent.change(screen.getByLabelText('Speak with'), { target: { value: 'google' } })
    fireEvent.change(screen.getByLabelText('API key'), { target: { value: 'nope' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save voice' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Google didn\'t accept the key.')
    expect(screen.getByLabelText('API key')).toHaveValue('nope')
  })

  it('says when the paid voice is being skipped, and can forget the key', async () => {
    serve({
      'GET config': () => answer({ ...CONNECTED, problem: 'This month\'s character limit has been reached.' }),
      'GET elevenlabs/voices': () => answer([]),
      'DELETE elevenlabs/key': () => answer(CONFIG),
    })
    await open()
    expect(screen.getByText(/character limit has been reached/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Remove key' }))
    await waitFor(() => expect(screen.getByLabelText('Speak with')).toHaveValue('alfred'))
  })

  it('refuses a monthly limit outside the allowed range', async () => {
    serve({ 'GET config': () => answer(CONNECTED), 'GET elevenlabs/voices': () => answer([]) })
    await open()
    fireEvent.change(screen.getByLabelText(/Characters a month/), { target: { value: '5' } })
    expect(screen.getByRole('button', { name: 'Save voice' })).toBeDisabled()
  })
})
