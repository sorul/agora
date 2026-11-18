import type { GroundingMode } from '../api/types.ts'

interface SimulationNoticeProps {
  mode?: GroundingMode
  // Documentary debates with the independent per-round fact-check.
  factCheck?: boolean
}

const NOTICES: Record<GroundingMode, string> = {
  simulation:
    'Modo simulación: portavoces simulados. Las posturas son argumentos ' +
    'hipotéticos, no posiciones oficiales de los partidos, y no han sido ' +
    'verificadas con documentos.',
  documentary:
    'Modo documental: las intervenciones citan documentos locales ' +
    'indexados. Las afirmaciones marcadas como [sin verificar] no tienen ' +
    'respaldo documental. No se ha realizado una verificación independiente ' +
    'de los hechos.',
}

const FACT_CHECK_NOTICE =
  'Modo documental: las intervenciones citan documentos locales ' +
  'indexados. Las afirmaciones marcadas como [sin verificar] no tienen ' +
  'respaldo documental. Tras cada ronda, un verificador independiente ' +
  'evalúa las afirmaciones solo con esos documentos.'

export function SimulationNotice({
  mode = 'simulation',
  factCheck = false,
}: SimulationNoticeProps) {
  return (
    <p className="notice" role="note">
      {mode === 'documentary' && factCheck ? FACT_CHECK_NOTICE : NOTICES[mode]}
    </p>
  )
}
