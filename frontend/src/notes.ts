// Raw notes on their way to the copilot: pasted text and files, before they are sent.

/** `id`: saved already, by a message that then didn't go through. */
export type NewNote = { title: string; text: string; id?: string }

/** Pasted text this long is a note of its own, not part of the message. */
export const isLong = (text: string) => text.length > 400 || text.trim().split('\n').length > 6

/** An email goes by its subject, a transcript or a chat by its first line if that names it, anything else by what it is. */
export function titleOf(text: string): string {
  const subject = /^(?:subject|meeting|channel):\s*(.+)$/im.exec(text.slice(0, 600))?.[1].replace(/^((re|fwd?):\s*)+/i, '').trim()
  return subject ? (subject.length > 60 ? `${subject.slice(0, 59).trimEnd()}…` : subject) : 'Pasted text'
}

/** A turn of a conversation (`who` is empty when the same person goes on), or a paragraph. */
export type NotePart = { who: string; time: string; text: string } | { head?: boolean; text: string }

const HEAD = /^(?:from|to|cc|date|sent|subject|meeting|channel):\s/i
const TURN = /^(?:\[?(\d{1,2}:\d{2}(?::\d{2})?)\]?\s+)?(\p{Lu}[\p{L}.'-]*(?: \p{Lu}[\p{L}.'-]*){0,2})(?:\s+(\d{1,2}:\d{2}(?::\d{2})?))?(?::\s+|\s{2,})(\S.*)$/u

/** A note's text in parts, to be read. No word is changed; only the line that is its title already is left out. */
export function partsOf(text: string, title: string): NotePart[] {
  const lines = text.trim().split(/\r?\n/)
  const named = lines.slice(0, 8).findIndex((l) => /^(?:subject|meeting|channel):/i.test(l) && titleOf(l) === title)
  if (named >= 0) lines.splice(named, 1)
  const turn = (l: string) => (HEAD.test(l) ? null : TURN.exec(l))
  const full = lines.filter((l) => l.trim())
  // One "Name: …" in an email is no conversation.
  const talk = full.filter(turn).length >= Math.max(3, full.length / 2)
  const parts: NotePart[] = []
  let last = ''
  let open = false
  for (const [i, line] of lines.entries()) {
    const t = talk ? turn(line) : null
    const before = parts.at(-1)
    if (t) {
      parts.push({ who: t[2] === last ? '' : t[2], time: t[1] ?? t[3] ?? '', text: t[4] })
      last = t[2]
      open = true
    } else if (!line.trim()) open = false
    else if (HEAD.test(line) && i < 8) {
      parts.push({ head: true, text: line })
      open = false
    } else if (open && before) before.text += `\n${line}`
    else {
      parts.push({ text: line })
      last = ''
      open = true
    }
  }
  return parts
}

/** "2-front-desk-chat.txt" is "Front desk chat". */
export function titleOfFile(name: string): string {
  const t = name.replace(/\.[a-z0-9]+$/i, '').replace(/^\d+[-_. ]+/, '').replace(/[-_]+/g, ' ').trim()
  return t ? t[0].toUpperCase() + t.slice(1) : name
}

export async function readFiles(files: Iterable<File>): Promise<{ notes: NewNote[]; refused: string[] }> {
  const notes: NewNote[] = []
  const refused: string[] = []
  for (const f of files) {
    const text = await f.text()
    // Word files, PDFs and pictures aren't text.
    if (!text.trim() || text.includes('\u0000') || text.startsWith('%PDF')) refused.push(f.name)
    else notes.push({ title: titleOfFile(f.name), text })
  }
  return { notes, refused }
}

/** Made-up material of a clinic, to try building from. */
export async function sampleNotes(): Promise<NewNote[]> {
  const files = import.meta.glob<string>('../../data/clinic-notes/cedar-grove/*.txt', { query: '?raw', import: 'default' })
  return Promise.all(Object.keys(files).sort().map(async (path) => ({ title: titleOfFile(path.split('/').pop()!), text: await files[path]() })))
}

/** Made-up material of the demo's own clinic, to paste: a transcript, an email and a chat. */
export async function demoNotes(): Promise<NewNote[]> {
  const files = import.meta.glob<string>('../../data/clinic-notes/lakeside/*.txt', { query: '?raw', import: 'default' })
  return Promise.all(Object.keys(files).sort().map(async (path) => ({ title: titleOfFile(path.split('/').pop()!), text: await files[path]() })))
}

/** What is asked when only notes are sent. */
export const askOf = (empty: boolean) => (empty ? 'Build the agent for this clinic from the attached notes.' : 'Read the attached notes and propose what should change in this agent.')
