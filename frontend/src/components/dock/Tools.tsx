import { Fragment, useEffect, useState } from 'react'
import { humanize, plural } from '../../logic'
import { openStep } from '../../nav'
import { useStore } from '../../store'
import { Hint } from '../../ui/Hint'
import { ChevronDownSmIcon, ChevronRightIcon } from '../../ui/Icons'

type Param = { type?: string | string[]; description?: string; enum?: unknown[] }

/** What a tool does. The rest of its description, and the ids in it, are written for the model. */
const whatItDoes = (description: string) => description.split(/(?<=\.) /)[0].replace(/ by its [a-z]+_id from [a-z_]+/, '')
/** What a tool asks for, in words: "patient_id" is the patient. */
const asks = (names: string[]) => humanize(names.map((n) => n.replace(/_id$/, '')).join(', '))

/** The tool as the model gets it. */
function ForTheModel({ name, description, params }: { name: string; description: string; params: { properties?: Record<string, Param>; required?: string[] } }) {
  return (
    <details className="tool-raw">
      <summary>Details<ChevronRightIcon /></summary>
      <p>{description}</p>
      <dl>
        <dt>Name</dt>
        <dd><code>{name}</code></dd>
        {Object.entries(params.properties ?? {}).map(([k, p]) => (
          <Fragment key={k}>
            <dt><code>{k}</code></dt>
            <dd>{[p.type].flat().filter(Boolean).join(' or ')}{p.enum ? ` (${p.enum.join(', ')})` : ''}{params.required?.includes(k) ? '' : ', optional'}{p.description && <span className="muted"> {p.description}</span>}</dd>
          </Fragment>
        ))}
      </dl>
    </details>
  )
}

/**
 * Read-only: the tools steps can use. They stand in for the clinic's
 * connected systems, on mock data, so they are listed, never created or edited here. Each description says what the tool returns.
 */
export function ToolsPanel({ agentId }: { agentId: string }) {
  const doc = useStore((s) => s.agents[agentId]?.draft)
  const tools = useStore((s) => s.tools)
  const focus = useStore((s) => s.toolsFocus)
  const [open, setOpen] = useState<string | null>(focus)
  // "See all tools" in a step opens the tab with that step's tool expanded.
  useEffect(() => {
    if (focus) {
      setOpen(focus)
      useStore.setState({ toolsFocus: null })
    }
  }, [focus])
  if (!doc) return null
  const rows = tools.map((t) => ({ t, usedBy: doc.nodes.filter((n) => n.tools.includes(t.name)).map((n) => n.name) }))
  // What this agent uses comes first.
  rows.sort((a, b) => Number(!a.usedBy.length) - Number(!b.usedBy.length))
  return (
    <div className="page tools-page">
      <div className="tools-title">
        <h2 className="ser h2">Tools</h2>
        <Hint text="A step can only use the tools you give it. All of them work on made-up records." />
      </div>
      {tools.length === 0 && <span className="sr-only" role="status">Loading tools</span>}
      <div className="tool-rows">
        {rows.map(({ t, usedBy }) => {
          const params = (t.parameters ?? {}) as { properties?: Record<string, Param>; required?: string[] }
          const needs = params.required ?? []
          const optional = Object.keys(params.properties ?? {}).filter((k) => !needs.includes(k))
          const isOpen = open === t.name
          return (
            <div key={t.name} className={`tool-row ${isOpen ? 'open' : ''}`}>
              <button className="tool-row-head" aria-expanded={isOpen} onClick={() => setOpen(isOpen ? null : t.name)}>
                <span className="strong small">{humanize(t.name)}</span>
                <span className="tool-row-end muted small">
                  {!isOpen && usedBy.length > 0 && `Used by ${plural(usedBy.length, 'step')}`}
                  {isOpen ? <ChevronDownSmIcon /> : <ChevronRightIcon />}
                </span>
              </button>
              {isOpen && (
                <div className="tool-open small">
                  <p>{whatItDoes(t.description)}</p>
                  <dl>
                    {needs.length > 0 && <><dt>Needs</dt><dd>{asks(needs)}</dd></>}
                    {optional.length > 0 && <><dt>Optional</dt><dd>{asks(optional)}</dd></>}
                    <dt>Used by</dt>
                    <dd>
                      {!usedBy.length && 'No step'}
                      {usedBy.map((n, i) => (
                        <span key={n}>
                          {i > 0 && ', '}
                          <button className="link small" onClick={() => openStep(agentId, n)}>{humanize(n)}</button>
                        </span>
                      ))}
                    </dd>
                  </dl>
                  <ForTheModel name={t.name} description={t.description} params={params} />
                </div>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
