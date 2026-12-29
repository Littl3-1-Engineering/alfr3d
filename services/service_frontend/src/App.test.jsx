import { describe, it, expect, afterEach, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import App from './App'
import { ThemeProvider } from './utils/ThemeContext'
import { AuthProvider } from './utils/AuthContext'
import { UiPrefsProvider } from './utils/UiPrefsContext'

const renderApp = () =>
  render(
    <ThemeProvider>
      <UiPrefsProvider>
        <AuthProvider>
          <App />
        </AuthProvider>
      </UiPrefsProvider>
    </ThemeProvider>
  )

describe('App', () => {
  afterEach(() => {
    window.history.pushState({}, '', '/')
  })

  it('renders the app', () => {
    renderApp()
    // Basic test - check if something renders
    expect(document.body).toBeTruthy()
  })

  it('gates the Domain page behind sign-in when unauthenticated', () => {
    window.history.pushState({}, '', '/domain')
    renderApp()
    expect(screen.getByText('Sign In Required')).toBeInTheDocument()
  })

  it('gates the Matrix page behind sign-in when unauthenticated', () => {
    window.history.pushState({}, '', '/matrix')
    renderApp()
    expect(screen.getByText('Sign In Required')).toBeInTheDocument()
  })

  it('gates Home behind sign-in, unless the backend allows open reads', async () => {
    renderApp()
    expect(screen.getByText('Sign In Required')).toBeInTheDocument()
    cleanup()

    vi.stubGlobal('fetch', vi.fn(async (url) => ({
      ok: true,
      status: 200,
      json: async () => (String(url).includes('setup-status') ? { state: 'claimed', open_reads: true } : []),
    })))
    renderApp()
    await waitFor(() => expect(screen.queryByText('Sign In Required')).not.toBeInTheDocument())
    vi.unstubAllGlobals()
  })

  it('shows no menu to somebody who is not signed in', () => {
    renderApp()
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument()
    expect(screen.queryByRole('navigation', { name: 'Main' })).not.toBeInTheDocument()
  })
})
