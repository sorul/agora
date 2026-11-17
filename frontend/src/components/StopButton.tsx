import type { DebateStatus } from '../api/types.ts'

interface StopButtonProps {
  status: DebateStatus
  onStop: () => void
}

export function StopButton({ status, onStop }: StopButtonProps) {
  if (status !== 'running') {
    return null
  }
  return (
    <button type="button" className="stop" onClick={onStop}>
      Detener debate
    </button>
  )
}
