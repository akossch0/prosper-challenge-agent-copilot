/** A message that ends by asking, with numbered answers: the text, and the answers. */
export function choices(text: string): { text: string; options: string[] } | null {
  const m = /^([\s\S]*\?\W*)\n+((?:\s*\d+[.)] .+(?:\n|$)){2,})\s*$/.exec(text)
  return m && { text: m[1].trim(), options: m[2].trim().split('\n').map((l) => l.replace(/^\s*\d+[.)] /, '').trim()) }
}
