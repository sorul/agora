export type AppView =
  | 'new'
  | 'active'
  | 'history'
  | 'documents'
  | 'analytics'
  | 'settings'

const VIEW_LABELS: Record<AppView, string> = {
  new: 'Nuevo debate',
  active: 'Debate activo',
  history: 'Historial',
  documents: 'Documentos',
  analytics: 'Analítica',
  settings: 'Configuración',
}

const VIEWS = Object.keys(VIEW_LABELS) as AppView[]

interface AppNavProps {
  current: AppView
  // «Debate activo» is only reachable once a debate is open.
  hasActiveDebate: boolean
  onSelect: (view: AppView) => void
}

export function AppNav({ current, hasActiveDebate, onSelect }: AppNavProps) {
  return (
    <nav className="app-nav" aria-label="Secciones">
      <ul>
        {VIEWS.map((view) => (
          <li key={view}>
            <button
              type="button"
              className={view === current ? 'nav-item current' : 'nav-item'}
              aria-current={view === current ? 'page' : undefined}
              disabled={view === 'active' && !hasActiveDebate}
              onClick={() => onSelect(view)}
            >
              {VIEW_LABELS[view]}
            </button>
          </li>
        ))}
      </ul>
    </nav>
  )
}
