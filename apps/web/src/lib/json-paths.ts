/** JSONPath suggestions for a sample response: leaf paths like $.slots[0].start (up to 50). */
export function jsonPaths(value: unknown, limit = 50): string[] {
  const out: string[] = []
  const walk = (v: unknown, path: string, depth: number) => {
    if (out.length >= limit || depth > 5) return
    if (Array.isArray(v)) {
      if (v.length === 0) out.push(path)
      else walk(v[0], `${path}[0]`, depth + 1)
    } else if (v && typeof v === 'object') {
      const entries = Object.entries(v as Record<string, unknown>)
      if (entries.length === 0) out.push(path)
      for (const [k, child] of entries)
        walk(child, /^[A-Za-z_]\w*$/.test(k) ? `${path}.${k}` : `${path}['${k}']`, depth + 1)
    } else out.push(path)
  }
  walk(value, '$', 0)
  return out
}
