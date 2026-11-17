import { useState } from 'react'
import { SimulationNotice } from './components/SimulationNotice.tsx'
import { DebateContainer } from './containers/DebateContainer.tsx'
import { DebateSetupContainer } from './containers/DebateSetupContainer.tsx'
import { DocumentsContainer } from './containers/DocumentsContainer.tsx'

function App() {
  const [debateId, setDebateId] = useState<string | null>(null)
  const [showDocuments, setShowDocuments] = useState(false)

  return (
    <main className="shell">
      <header className="app-header">
        <h1>Ágora</h1>
        <p>Plataforma de debates políticos multiagente</p>
        <button
          type="button"
          className="secondary toggle"
          aria-expanded={showDocuments}
          aria-controls="documents-panel"
          onClick={() => setShowDocuments((shown) => !shown)}
        >
          {showDocuments ? 'Ocultar documentos' : 'Documentos'}
        </button>
      </header>
      {/* Kept outside the debate flow, so a running debate stays mounted. */}
      <div id="documents-panel" hidden={!showDocuments}>
        {showDocuments && <DocumentsContainer />}
      </div>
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
