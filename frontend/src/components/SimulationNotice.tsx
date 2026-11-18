import type { GroundingMode } from '../api/types.ts'

interface SimulationNoticeProps {
  mode?: GroundingMode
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

export function SimulationNotice({ mode = 'simulation' }: SimulationNoticeProps) {
  return (
    <p className="notice" role="note">
      {NOTICES[mode]}
    </p>
  )
}
