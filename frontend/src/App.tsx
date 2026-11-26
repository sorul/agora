import { useState } from 'react'
import { type AppView, AppNav } from './components/AppNav.tsx'
import { AnalyticsContainer } from './containers/AnalyticsContainer.tsx'
import { DebateContainer } from './containers/DebateContainer.tsx'
import { DebateSetupContainer } from './containers/DebateSetupContainer.tsx'
import { DocumentsContainer } from './containers/DocumentsContainer.tsx'
import { HistoryContainer } from './containers/HistoryContainer.tsx'
import { SettingsContainer } from './containers/SettingsContainer.tsx'

// The debate shown in «Debate activo». `autoStart` only for a debate
// just created in the setup; one opened from the history never starts
// or resumes by itself.
interface ActiveDebate {
  id: string
  autoStart: boolean
}

function App() {
  const [view, setView] = useState<AppView>('new')
  const [active, setActive] = useState<ActiveDebate | null>(null)

  const open = (id: string, autoStart: boolean) => {
    setActive({ id, autoStart })
    setView('active')
  }

  return (
    <main className="shell">
      <header className="app-header">
        <h1>Ágora</h1>
        <p>Plataforma de debates políticos multiagente</p>
        <AppNav
          current={view}
          hasActiveDebate={active !== null}
          onSelect={setView}
        />
      </header>
      {/* Kept outside the section switch, so a running debate stays
          mounted (and connected) while another section is shown. */}
      {active !== null && (
        <div hidden={view !== 'active'}>
          <DebateContainer
            key={active.id}
            debateId={active.id}
            autoStart={active.autoStart}
          />
        </div>
      )}
      {view === 'new' && (
        <DebateSetupContainer onCreated={(id) => open(id, true)} />
      )}
      {view === 'history' && (
        <HistoryContainer
          onOpen={(id) => open(id, false)}
          onDuplicated={(id) => open(id, false)}
          onDeleted={(id) => {
            if (active?.id === id) setActive(null)
          }}
        />
      )}
      {view === 'documents' && <DocumentsContainer />}
      {view === 'analytics' && (
        <AnalyticsContainer initialDebateId={active?.id ?? null} />
      )}
      {view === 'settings' && <SettingsContainer />}
    </main>
  )
}

export default App
