import { useEffect, type RefObject } from 'react'
import { callNow, deleteStep, deleteTransition, saveNow } from './commands'
import { useStore } from './store'

/** The editor's shortcuts: ⌘S, ⌘↵, ⌘Z and ⇧⌘Z, Delete and Escape. They act while focus is inside `root`, or nowhere. */
export function useEditorKeys(agentId: string, root: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const s = useStore.getState()
      const t = e.target as HTMLElement
      // Only text entry keeps its own keys. Checkboxes, dropdowns and buttons have no undo of their own.
      const TEXT_TYPES = ['text', 'search', 'number', 'email', 'url', 'tel', 'password']
      const typing = !!t && (t.tagName === 'TEXTAREA' || t.isContentEditable || (t.tagName === 'INPUT' && TEXT_TYPES.includes((t as HTMLInputElement).type)))
      // A name field nobody has typed in yet (right after an insert) has nothing to undo: the document undo applies.
      const pristine = typing && t.dataset.pristine === 'true'
      const mod = e.metaKey || e.ctrlKey
      if (s.dialog) return
      // Keys belong to the area in focus: with nothing focused (the page itself), that's the editor.
      if (t !== document.body && !root.current?.contains(t)) return
      // Save and call work wherever focus is.
      if (mod && e.key.toLowerCase() === 's') {
        e.preventDefault()
        void saveNow(agentId)
        return
      }
      if (mod && e.key === 'Enter') {
        e.preventDefault()
        callNow(agentId)
        return
      }
      if (mod && e.key.toLowerCase() === 'z' && (!typing || pristine)) {
        e.preventDefault()
        e.shiftKey ? s.redo(agentId) : s.undo(agentId)
        return
      }
      if (typing) return
      // Delete acts on the selection only from the canvas, never from a focused control in the inspector.
      const onCanvas = t === document.body || (!!t?.closest('.graph-wrap') && t.tagName !== 'SELECT')
      if ((e.key === 'Delete' || e.key === 'Backspace') && onCanvas) {
        const cur = s.sel
        if (cur?.kind === 'step') {
          e.preventDefault()
          deleteStep(agentId, cur.name)
        } else if (cur?.kind === 'edge') {
          e.preventDefault()
          deleteTransition(agentId, cur.source, cur.id, cur.global)
        }
        return
      }
      if (e.key === 'Escape') s.select(null)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [agentId, root])
}
