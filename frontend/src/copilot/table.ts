const cells = (line: string) => line.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim())

/** A markdown table: a row of names, a row of dashes, the rows. Null when it is none. */
export function tableOf(lines: string[]): { head: string[]; rows: string[][] } | null {
  if (!lines[0].includes('|') || !/^[\s|:-]*-[\s|:-]*$/.test(lines[1] ?? '') || !lines[1].includes('|')) return null
  return { head: cells(lines[0]), rows: lines.slice(2).map(cells) }
}
