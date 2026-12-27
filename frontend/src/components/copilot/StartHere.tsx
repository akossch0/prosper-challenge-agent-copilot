import { sampleNotes, type NewNote } from '../../notes'
import { FileIcon } from '../../ui/Icons'

/** What an agent without steps is asked first, over the box to answer in. */
export function StartHere() {
  return (
    <div className="cp-empty">
      <h2 className="ser h2">What should this agent do?</h2>
    </div>
  )
}

/** `quiet`: in the row under the box. */
export function SampleNotes({ quiet, onPick }: { quiet?: boolean; onPick: (notes: NewNote[]) => void }) {
  return (
    <button className={quiet ? 'cp-pick' : 'nt-chip cp-sample'} title="Made-up notes of Cedar Grove Family Practice" onClick={() => void sampleNotes().then(onPick)}>
      <FileIcon />
      Try a sample
    </button>
  )
}
