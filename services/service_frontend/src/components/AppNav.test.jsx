import { describe, it, expect, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import AppNav, { BottomNav } from './AppNav'

const show = (ui, at = '/') =>
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[at]}>{ui}</MemoryRouter></QueryClientProvider>)

describe('AppNav', () => {
  it.each([
    ['/', 'Home'], ['/domain?tab=devices', 'House'], ['/matrix', 'Routines'],
    ['/matrix?tab=routines', 'Routines'], ['/matrix?tab=system', 'System'], ['/matrix?tab=music', 'System'],
  ])('marks where %s belongs', (at, name) => {
    show(<BottomNav />, at)
    const here = screen.getAllByRole('link').filter((link) => link.getAttribute('aria-current') === 'page')
    expect(here.map((link) => link.textContent)).toEqual([name])
  })

  it('offers only signing in to somebody who has not', () => {
    const onSignIn = vi.fn()
    show(<AppNav onSignIn={onSignIn} />)
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(onSignIn).toHaveBeenCalled()
  })
})
