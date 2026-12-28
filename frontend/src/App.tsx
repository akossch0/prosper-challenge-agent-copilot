import { useEffect } from 'react'
import { syncUrl } from './nav'
import { useStore } from './store'
import { DeleteAgentDialog, NewAgentDialog } from './components/Agents'
import { Editor } from './components/Editor'
import { StartPage } from './components/Start'
import { DemoSwitcher, StartOverDialog } from './components/Demo'

export default function App() {
  const route = useStore((s) => s.route)
  const dialog = useStore((s) => s.dialog)
  const toast = useStore((s) => s.toast)
  const toastUndo = useStore((s) => s.toastUndo)
  const toastLink = useStore((s) => s.toastLink)

  useEffect(() => useStore.getState().init(), [])
  useEffect(syncUrl, [])

  return (
    <div className="app">
      {route.page === 'agents' && <StartPage />}
      {route.page === 'editor' && <Editor agentId={route.id} />}
      <DemoSwitcher />

      {dialog?.kind === 'newAgent' && <NewAgentDialog how={dialog.how} from={dialog.from} />}
      {dialog?.kind === 'startOver' && <StartOverDialog withFix={dialog.withFix} />}
      {dialog?.kind === 'confirmDeleteAgent' && <DeleteAgentDialog id={dialog.id} />}
      {toast && (
        <div className={`toast ${toastLink ? 'wide' : ''}`} role="status">
          {toast}
          {toastLink && (
            <button
              className="toast-undo"
              onClick={() => {
                useStore.setState({ toast: null })
                toastLink.go()
              }}
            >
              {toastLink.label}
            </button>
          )}
          {toastUndo && (
            <button
              className="toast-undo"
              onClick={() => {
                // Undo raises its own toast, naming what it undid.
                useStore.getState().undo(toastUndo)
              }}
            >
              Undo
            </button>
          )}
        </div>
      )}
    </div>
  )
}
