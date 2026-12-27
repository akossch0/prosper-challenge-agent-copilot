import { CopilotIcon } from '../../ui/Icons'

/** Opens the copilot: first in every app bar, left of the logo. `on`: it is open. `working`: it is on something, so the icon turns. */
export function CopilotButton({ on, working, title, onClick }: { on?: boolean; working?: boolean; title: string; onClick: () => void }) {
  return (
    <button className={`cp-toggle ${on ? 'on' : ''} ${working ? 'working' : ''}`} aria-label="Copilot" aria-pressed={on} title={title} onClick={onClick}>
      <CopilotIcon />
    </button>
  )
}
