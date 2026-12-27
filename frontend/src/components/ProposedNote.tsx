import { useStore } from '../store'

/** What is on screen is a proposed change, and the way back to the draft. */
export function ProposedNote({ first }: { /** A whole first draft. */ first?: boolean }) {
  return (
    <>
      <strong>{first ? 'Proposed first draft' : 'Proposed change'}</strong>
      <button className="link" onClick={() => useStore.getState().hidePreview()}>Hide</button>
    </>
  )
}
