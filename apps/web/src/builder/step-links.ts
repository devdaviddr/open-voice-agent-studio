/** Split assistant text into plain parts and [[node_id]] step references (builder-assistant FR-9). */
export type Part = { text: string } | { nodeId: string; label: string }

export function stepLinks(text: string, labels: Record<string, string>): Part[] {
  const parts: Part[] = []
  let last = 0
  for (const m of text.matchAll(/\[\[([^\]]+)\]\]/g)) {
    const ref = m[1].trim()
    // Accept an id, or a label the model wrote instead.
    const id =
      ref in labels ? ref : Object.keys(labels).find((k) => labels[k].toLowerCase() === ref.toLowerCase())
    if (m.index > last) parts.push({ text: text.slice(last, m.index) })
    parts.push(id ? { nodeId: id, label: labels[id] } : { text: ref })
    last = m.index + m[0].length
  }
  if (last < text.length) parts.push({ text: text.slice(last) })
  return parts
}
