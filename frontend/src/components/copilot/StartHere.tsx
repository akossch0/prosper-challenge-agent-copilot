import { SAMPLE_ASK, sampleNotes, type NewNote } from '../../notes'
import { FileIcon } from '../../ui/Icons'

/** What an agent without steps is asked first, over the box to answer in. */
export function StartHere() {
  return (
    <div className="cp-empty">
      <h2 className="ser h2">What should this agent do?</h2>
    </div>
  )
}

/** `quiet`: in the row under the box. `ask`: what to ask with the notes, unless something is typed already. */
export function SampleNotes({ quiet, onPick }: { quiet?: boolean; onPick: (notes: NewNote[], ask: string) => void }) {
  return (
    <button className={quiet ? 'cp-pick' : 'nt-chip cp-sample'} title="Made-up notes of Lakeside Family Clinic" onClick={() => void sampleNotes().then((notes) => onPick(notes, SAMPLE_ASK))}>
      <FileIcon />
      Try a sample
    </button>
  )
}
