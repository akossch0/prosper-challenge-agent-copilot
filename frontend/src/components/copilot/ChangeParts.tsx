import type { ReactNode } from 'react'
import { cardParts, type CardParts } from '../../copilot/edits'
import { filled } from '../../callers'
import type { Edits, EditField, Proposal } from '../../copilot/types'
import { humanize, plainNames, plural } from '../../logic'
import { useStore } from '../../store'
import type { Place } from '../../store/types'
import { FlagIcon, GearIcon, GraphIcon } from '../../ui/Icons'
import { AgentRow, EditText, Field, GuidelineRow, Opens, Rows } from './EditRows'

const ICON: Record<Place, ReactNode> = { graph: <GraphIcon />, guidelines: <FlagIcon size={16} />, settings: <GearIcon size={16} /> }
/** What a press on a place does, and whether the change is on screen there right now. */
export type ShowIn = { on: Place[]; press: (place: Place) => void }

function PlaceButton({ place, show, children }: { place: Place; show: ShowIn; children: ReactNode }) {
  const on = show.on.includes(place)
  return (
    <button className={`cc-place ${on ? 'on' : ''}`} aria-pressed={on} title={`Show in ${place === 'graph' ? 'the graph' : place}`} onClick={() => show.press(place)}>
      {ICON[place]}
      {children}
    </button>
  )
}

/** Where to look at the change, with how much there is. `show` is null when there is nothing to show any more. */
export function Places({ edits, show }: { edits: Edits; show: ShowIn | null }) {
  const parts = cardParts(edits)
  if (!show || !parts.graph) return null
  return (
    <div className="cc-places">
      <PlaceButton place="graph" show={show}>{parts.graph}</PlaceButton>
      {edits.guidelines.length > 0 && <PlaceButton place="guidelines" show={show}>{plural(edits.guidelines.length, 'guideline')}</PlaceButton>}
      {parts.settings.length > 0 && <PlaceButton place="settings" show={show}>Settings</PlaceButton>}
    </div>
  )
}

/** The first field needs no name when it is the instructions: that is what one expects under a step. */
function Told({ fields }: { fields: EditField[] }) {
  return (
    <div className="cc-told">
      {fields.map((f, i) =>
        i === 0 && f.field === 'task_messages' ? (
          // A text that is new as a whole reads better without a colour.
          <p key={f.field}>{f.before ? <EditText before={String(f.before)} after={String(f.after ?? '')} /> : plainNames(String(f.after ?? ''))}</p>
        ) : (
          <Field key={f.field} f={f} whole />
        ),
      )}
    </div>
  )
}

const line = (name: string, what: string) => (
  <>
    <span className="cc-name">{name}</span>
    <span className="ed-what ellipsis">{what}</span>
  </>
)

/** Steps beyond this are one row that opens to them. */
const MANY = 6

/** Who the copilot wrote to call the new agent: their names, each opening to what they want. */
function TestCallers({ callers }: { callers: NonNullable<Proposal['new_callers']> }) {
  const records = useStore((s) => s.records)
  const say = (text: string, id: string | null) => filled(text, records.find((r) => r.id === id))
  return (
    <li>
      <Opens line={line(plural(callers.length, 'test caller'), 'who they are')}>
        <ul className="cc-rows cc-inner">
          {callers.map((c) => (
            <li key={c.id}>
              <Opens line={line(c.name, '')}>
                <div className="cc-told">
                  <p>{say(c.caller, c.record_id)}</p>
                  <p>{say(c.goal, c.record_id)}</p>
                </div>
              </Opens>
            </li>
          ))}
        </ul>
      </Opens>
    </li>
  )
}

function Instructions({ persona, steps, callers }: Pick<CardParts, 'persona' | 'steps'> & { callers: Proposal['new_callers'] }) {
  const rows = steps.map((e) => (
    <li key={e.id}>
      <Opens start={steps.length === 1 && !persona} line={line(humanize(e.name), e.change === 'added' ? 'new step' : e.fields.map((f) => f.label.toLowerCase()).join(', '))}>
        <Told fields={e.fields} />
      </Opens>
    </li>
  ))
  return (
    <ul className="cc-rows ed-rows" aria-label="Instructions">
      {persona && (
        <li>
          <Opens line={line('Persona', persona.before ? 'instructions' : 'new')}>
            <Told fields={[{ field: 'task_messages', label: '', before: persona.before, after: persona.after }]} />
          </Opens>
        </li>
      )}
      {steps.length > MANY ? (
        <li>
          <Opens line={line(plural(steps.length, 'step'), 'their instructions')}>
            <ul className="cc-rows cc-inner">{rows}</ul>
          </Opens>
        </li>
      ) : (
        rows
      )}
      {!!callers?.length && <TestCallers callers={callers} />}
    </ul>
  )
}

/** The words that change: instructions, guidelines and settings. What only moves is for the graph to show. */
/** `callers`: those written for a new agent. */
export function ChangeParts({ edits, show, callers }: { edits: Edits; show: ShowIn | null; callers?: Proposal['new_callers'] }) {
  const { graph, persona, steps, worded, settings } = cardParts(edits)
  const lines = edits.guidelines
  // Without a graph to show there is no row of places: the button is with what it shows.
  const button = (place: Place, name: string) => show && !graph && <div className="cc-places"><PlaceButton place={place} show={show}>{name}</PlaceButton></div>
  // A whole new agent brings many: they are read in their own tab.
  const listed = lines.length > 0 && !(show && graph && lines.length > MANY && lines.every((g) => g.change === 'added'))
  return (
    <>
      {(persona || steps.length > 0) && (
        <div className="cc-sec">
          <Instructions persona={persona} steps={steps} callers={callers} />
          {persona && !settings.length && button('settings', 'Settings')}
        </div>
      )}
      {worded.length > 0 && <div className="cc-sec"><Rows rows={worded} of="transitions">{(e, short) => <AgentRow e={e} short={short} />}</Rows></div>}
      {listed && (
        <div className="cc-sec" role="group" aria-label="Guidelines">
          <Rows rows={lines} of="guidelines">{(g, short) => <GuidelineRow g={g} short={short} />}</Rows>
          {button('guidelines', 'Guidelines')}
        </div>
      )}
      {settings.length > 0 && (
        <div className="cc-sec" role="group" aria-label="Settings">
          <Rows rows={settings} of="settings">{(e, short) => <AgentRow e={e} short={short} />}</Rows>
          {button('settings', 'Settings')}
        </div>
      )}
    </>
  )
}
