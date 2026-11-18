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
})
