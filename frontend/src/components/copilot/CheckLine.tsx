import type { ReactNode } from 'react'
import type { CheckRow } from '../../copilot/types'
import { plainNames } from '../../logic'
import { DashIcon, ShieldIcon, TickIcon, WarnIcon } from '../../ui/Icons'
import { Ring } from '../../ui/Ring'

const MARKS: Record<CheckRow['state'], ReactNode> = {
  problem: <WarnIcon size={16} />,
  risk: <WarnIcon size={16} />,
  running: <Ring />,
  ok: <TickIcon />,
  holds: <ShieldIcon />,
  untested: <Ring still />,
  old: <DashIcon />,
}
/** What the mark says, for who can't see it. */
const SAID: Partial<Record<CheckRow['state'], string>> = { problem: 'Problem: ', risk: 'Risk: ', running: 'Running: ', old: 'Not new: ' }

/** One result of the checks, with its mark: on the card and in the versions. */
export function CheckLine({ row }: { row: Pick<CheckRow, 'state' | 'text'> & { value?: string | null; detail?: string | null } }) {
  return (
    <>
      <span className="ck-mark">{MARKS[row.state]}</span>
      <span className="ck-text">
        <span className="ck-say">{SAID[row.state] && <span className="sr-only">{SAID[row.state]}</span>}{plainNames(row.text)}</span>
        {row.detail && <span className="ck-sub">{plainNames(row.detail)}</span>}
      </span>
      {row.value && <span className="ck-val">{row.value}</span>}
    </>
  )
}
