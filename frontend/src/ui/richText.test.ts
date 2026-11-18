import { describe, expect, it } from 'vitest'
import { realParties } from '../test/fixtures.ts'
import { mentionTargets, tokenizeContent } from './richText.ts'

const targets = mentionTargets(
  realParties.filter((p) => ['pp', 'democracia21', 'psoe'].includes(p.id)),
)

describe('tokenizeContent', () => {
  it('marks participant handles as mentions', () => {
    expect(tokenizeContent('Pregunto a @PP y a @D21.', targets)).toEqual([
      { kind: 'text', text: 'Pregunto a ' },
      { kind: 'mention', text: '@PP', target: targets.get('PP') },
      { kind: 'text', text: ' y a ' },
      { kind: 'mention', text: '@D21', target: targets.get('D21') },
      { kind: 'text', text: '.' },
    ])
  })

  it('keeps unknown handles and partial matches as plain text', () => {
    const text = '@PODEMOS @PPX @pp correo@PP @PSOE_ @FA'
    expect(tokenizeContent(text, targets)).toEqual([{ kind: 'text', text }])
  })

  it('accepts punctuation around a handle', () => {
    const tokens = tokenizeContent('(@PSOE), ¿@PP?', targets)
    expect(tokens.filter((t) => t.kind === 'mention').map((t) => t.text))
      .toEqual(['@PSOE', '@PP'])
  })

  it('labels unverified and hypothetical markers', () => {
    expect(
      tokenizeContent('[hipotético] Bajaría el IVA [sin verificar].', targets),
    ).toEqual([
      { kind: 'hypothetical', text: '[hipotético]' },
      { kind: 'text', text: ' Bajaría el IVA ' },
      { kind: 'unverified', text: '[sin verificar]' },
      { kind: 'text', text: '.' },
    ])
  })

  it('turns resolution markers into tokens with a normalized ref', () => {
    expect(
      tokenizeContent(
        'Lo dije mal [RECTIFICO V-1A2b3c] y @PP [ reconozco v - abcdef12 ].',
        targets,
      ),
    ).toEqual([
      { kind: 'text', text: 'Lo dije mal ' },
      {
        kind: 'resolution',
        text: '[RECTIFICO V-1A2b3c]',
        resolution: 'corrected',
        ref: 'V-1a2b3c',
      },
      { kind: 'text', text: ' y ' },
      { kind: 'mention', text: '@PP', target: targets.get('PP') },
      { kind: 'text', text: ' ' },
      {
        kind: 'resolution',
        text: '[ reconozco v - abcdef12 ]',
        resolution: 'acknowledged',
        ref: 'V-abcdef12',
      },
      { kind: 'text', text: '.' },
    ])
  })

  it('leaves malformed markers as text', () => {
    expect(tokenizeContent('[RECTIFICO V-12] [CORRIJO V-123456]', targets))
      .toEqual([{ kind: 'text', text: '[RECTIFICO V-12] [CORRIJO V-123456]' }])
  })
})
