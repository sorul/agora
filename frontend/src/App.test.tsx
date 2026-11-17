import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import App from './App.tsx'

afterEach(cleanup)

describe('App', () => {
  it('shows the Spanish product heading and subtitle', () => {
    render(<App />)

    expect(
      screen.getByRole('heading', { level: 1, name: 'Ágora' }),
    ).toBeDefined()
    expect(
      screen.getByText('Plataforma de debates políticos multiagente'),
    ).toBeDefined()
  })
})
