interface DebateNoticeProps {
  // The independent per-round fact-check is on.
  factCheck?: boolean
}

// Every debate is documentary; the spokespersons are always simulated.
const DISCLAIMER =
  'Portavoces simulados: sus intervenciones no son posiciones oficiales ' +
  'de los partidos. Las intervenciones citan documentos locales ' +
  'indexados. Las afirmaciones marcadas como [sin verificar] no tienen ' +
  'respaldo documental.'

const NO_FACT_CHECK =
  'No se ha realizado una verificación independiente de los hechos.'

const FACT_CHECK =
  'Tras cada ronda, un verificador independiente evalúa las afirmaciones ' +
  'solo con esos documentos.'

export function DebateNotice({ factCheck = false }: DebateNoticeProps) {
  return (
    <p className="notice" role="note">
      {`${DISCLAIMER} ${factCheck ? FACT_CHECK : NO_FACT_CHECK}`}
    </p>
  )
}
