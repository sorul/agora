import { useState } from 'react'
import { SimulationNotice } from './components/SimulationNotice.tsx'
import { DebateContainer } from './containers/DebateContainer.tsx'
import { DebateSetupContainer } from './containers/DebateSetupContainer.tsx'

function App() {
  const [debateId, setDebateId] = useState<string | null>(null)

  return (
    <main className="shell">
      <header className="app-header">
        <h1>Ágora</h1>
        <p>Plataforma de debates políticos multiagente</p>
      </header>
      <SimulationNotice />
      {debateId === null ? (
        <DebateSetupContainer onCreated={setDebateId} />
      ) : (
        <>
          <DebateContainer key={debateId} debateId={debateId} />
          <button
            type="button"
            className="secondary"
            onClick={() => setDebateId(null)}
          >
            Nuevo debate
          </button>
        </>
      )}
    </main>
  )
}

export default App
