import {
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from '@testing-library/react'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { document, parties, realParties } from '../test/fixtures.ts'
import { mentionTargets } from '../ui/richText.ts'
import { DebateStatusBar } from './DebateStatusBar.tsx'
import { DocumentList } from './DocumentList.tsx'
import { DocumentUploadForm } from './DocumentUploadForm.tsx'
import { InterventionCard } from './InterventionCard.tsx'
import { PartySelector } from './PartySelector.tsx'

afterEach(cleanup)

const [psoe, pp, , frenteAmplio, , , democracia21] = realParties

function partyVar(element: Element, name: string): string {
  return (element as HTMLElement).style.getPropertyValue(name)
}

function Selector() {
  const [selected, setSelected] = useState<string[]>([])
  return (
    <PartySelector
      parties={realParties}
      selected={selected}
      onToggle={(id) =>
        setSelected((current) =>
          current.includes(id)
            ? current.filter((value) => value !== id)
            : [...current, id],
        )
      }
    />
  )
}

describe('PartySelector with the real catalog', () => {
  it('lists the seven parties in catalog order with their handles', () => {
    render(<Selector />)

    const options = screen.getAllByRole('listitem')
    expect(options.map((item) => item.textContent)).toEqual([
      'PSOE@PSOE',
      'PP@PP',
      'Podemos@PODEMOS',
      'Frente Amplio@FA',
      'Vox@VOX',
      'SALF@SALF',
      'Democracia 21@D21',
    ])
    const labels = options.map((item) => item.querySelector('label')!)
    expect(labels.map((label) => partyVar(label, '--party-color'))).toEqual(
      realParties.map((p) => p.color),
    )
    expect(
      options.every((item) => item.querySelector('.party-swatch') !== null),
    ).toBe(true)
  })

  it('does not repeat the spokesperson name when it is the party name', () => {
    render(<Selector />)

    expect(screen.queryByText('Portavoz')).toBeNull()
    expect(
      within(screen.getAllByRole('listitem')[0]).getAllByText(/PSOE/),
    ).toHaveLength(2)
  })

  it('selects any subset and shows the speaking turn as text', () => {
    render(<Selector />)

    fireEvent.click(screen.getByLabelText(/Democracia 21/))
    fireEvent.click(screen.getByLabelText(/Frente Amplio/))
    fireEvent.click(screen.getByLabelText(/^PP/))

    const checked = screen.getAllByRole('checkbox', { checked: true })
    expect(checked).toHaveLength(3)
    expect(
      screen.getByLabelText<HTMLInputElement>(/Democracia 21/).checked,
    ).toBe(true)
    expect(screen.getByLabelText(/Democracia 21/).closest('label')?.textContent)
      .toContain('Turno 1')
    expect(screen.getByLabelText(/Frente Amplio/).closest('label')?.textContent)
      .toContain('Turno 2')

    fireEvent.click(screen.getByLabelText(/Frente Amplio/))
    expect(screen.getAllByRole('checkbox', { checked: true })).toHaveLength(2)
    expect(screen.getByLabelText(/^PP/).closest('label')?.textContent)
      .toContain('Turno 2')
  })

  it('shows a fictional spokesperson name next to its party', () => {
    render(<PartySelector parties={parties} selected={[]} onToggle={vi.fn()} />)

    expect(screen.getByLabelText(/Ana Alfa/).closest('label')?.textContent)
      .toBe('Partido Alfa@PALAna Alfa')
  })
})

describe('InterventionCard party identity', () => {
  const targets = mentionTargets([psoe, pp, democracia21])

  function card(
    props: Partial<Parameters<typeof InterventionCard>[0]> = {},
  ) {
    return render(
      <InterventionCard
        acronym="D21"
        partyName="Democracia 21"
        color="#F4C430"
        spokespersonName="Democracia 21"
        roundNumber={1}
        kind="opening"
        content="Texto."
        mentions={[]}
        mentionTargets={targets}
        {...props}
      />,
    )
  }

  it('shows the party name and a handle badge in the party color', () => {
    const { container } = card()

    expect(
      screen.getByRole('heading', { level: 3, name: 'Democracia 21' }),
    ).toBeDefined()
    const badge = screen.getByText('@D21')
    expect(badge.getAttribute('title')).toBe('Democracia 21')
    expect(partyVar(badge, '--party-color')).toBe('#F4C430')
    expect(partyVar(badge, '--party-text')).toBe('#000000')
    const article = container.querySelector('article')!
    expect(partyVar(article, '--party-color')).toBe('#F4C430')
  })

  it('uses white text on dark party colors', () => {
    card({ acronym: 'PP', partyName: 'PP', color: '#0056A6' })

    expect(partyVar(screen.getByText('@PP'), '--party-text')).toBe('#FFFFFF')
  })

  it('hides the spokesperson name when it equals the party name', () => {
    const { container } = card()

    expect(container.querySelector('.spokesperson')).toBeNull()
    expect(screen.getAllByText('Democracia 21')).toHaveLength(1)
  })

  it('keeps a fictional spokesperson of a historical debate, muted', () => {
    card({
      acronym: 'PAL',
      partyName: 'Partido Alfa',
      color: '#2F6FB0',
      spokespersonName: 'Ana Alfa',
    })

    expect(screen.getByText('Ana Alfa').className).toBe('spokesperson')
  })

  it('renders participant mentions only as colored badges', () => {
    const { container } = card({
      content: 'Pregunto a @PP, no a @PODEMOS; y a @D21. Y @PSOE?',
    })

    const mentions = [...container.querySelectorAll('abbr.mention')]
    expect(mentions.map((m) => m.textContent)).toEqual([
      '@PP',
      '@D21',
      '@PSOE',
    ])
    expect(mentions.map((m) => m.getAttribute('title'))).toEqual([
      'PP',
      'Democracia 21',
      'PSOE',
    ])
    expect(partyVar(mentions[0], '--party-color')).toBe('#0056A6')
    expect(container.querySelector('.content')?.textContent).toBe(
      'Pregunto a @PP, no a @PODEMOS; y a @D21. Y @PSOE?',
    )
  })

  it('highlights hypothetical arguments apart from unverified claims', () => {
    const { container } = card({
      content: '[hipotético] Bajaría el IVA. El paro sube [sin verificar].',
    })

    // Discreet badges with a tooltip, not the literal bracketed text.
    const hypothetical = container.querySelector('mark.hypothetical')
    expect(hypothetical?.textContent).toBe('hipotético')
    expect(hypothetical?.getAttribute('title')).toMatch(/hipotética/)
    const unverified = container.querySelector('mark.unverified')
    expect(unverified?.textContent).toBe('sin verificar')
    expect(unverified?.getAttribute('title')).toMatch(/sin respaldo/i)
    expect(container.textContent).not.toContain('[hipotético]')
  })
})

describe('party badges elsewhere', () => {
  it('lists the debate participants in the status bar', () => {
    render(
      <DebateStatusBar
        status="running"
        reason={null}
        message={null}
        currentRound={1}
        costs={null}
        participants={[psoe, frenteAmplio]}
      />,
    )

    const list = screen.getByRole('list', { name: 'Partidos participantes' })
    const badge = within(list).getByText('Frente Amplio')
    expect(badge.getAttribute('title')).toBe('@FA')
    expect(partyVar(badge, '--party-color')).toBe('#E75480')
  })

  it('shows the party of a document as a badge', () => {
    render(
      <DocumentList
        documents={[document('d-1', 'programa.pdf', { party_id: 'vox' })]}
        parties={realParties}
        activity={{}}
        locked={false}
        onReindex={vi.fn()}
        onDelete={vi.fn()}
      />,
    )

    const badge = screen.getByText('Vox')
    expect(badge.className).toBe('party-badge')
    expect(partyVar(badge, '--party-color')).toBe('#63BE21')
  })

  it('shows the chosen party color next to the upload select', () => {
    render(
      <DocumentUploadForm
        parties={realParties}
        busy={false}
        onUpload={vi.fn()}
      />,
    )

    expect(screen.queryByTestId('party-swatch')).toBeNull()
    expect(screen.getByRole('option', { name: 'Frente Amplio (@FA)' }))
      .toBeDefined()

    fireEvent.change(screen.getByLabelText('Partido'), {
      target: { value: 'salf' },
    })

    expect(partyVar(screen.getByTestId('party-swatch'), '--party-color'))
      .toBe('#795548')
  })
})
