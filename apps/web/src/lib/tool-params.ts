/** The tool editor's parameter form ⇄ JSON Schema (spec/tools FR-2). Builders never edit JSON. */

export type ParamType = 'string' | 'number' | 'integer' | 'boolean' | 'enum'

export type ParamRow = {
  name: string
  type: ParamType
  required: boolean
  description: string
  /** Choices for `enum`, comma separated in the form. */
  options: string[]
}

type Prop = { type?: string; description?: string; enum?: unknown[] }
export type ObjectSchema = { type: 'object'; properties: Record<string, Prop>; required?: string[] }

export const PARAM_NAME = /^[a-z_][a-z0-9_]*$/

export function toSchema(rows: ParamRow[]): ObjectSchema {
  const properties: Record<string, Prop> = {}
  for (const r of rows) {
    if (!r.name) continue
    const prop: Prop =
      r.type === 'enum' ? { type: 'string', enum: r.options.filter(Boolean) } : { type: r.type }
    if (r.description.trim()) prop.description = r.description.trim()
    properties[r.name] = prop
  }
  return {
    type: 'object',
    properties,
    required: rows.filter((r) => r.name && r.required).map((r) => r.name),
  }
}

export function fromSchema(schema: unknown): ParamRow[] {
  const s = (schema ?? {}) as Partial<ObjectSchema>
  const required = new Set(s.required ?? [])
  return Object.entries(s.properties ?? {}).map(([name, p]) => {
    const isEnum = Array.isArray(p.enum)
    const type: ParamType = isEnum
      ? 'enum'
      : p.type === 'number' || p.type === 'integer' || p.type === 'boolean'
        ? p.type
        : 'string'
    return {
      name,
      type,
      required: required.has(name),
      description: p.description ?? '',
      options: isEnum ? (p.enum ?? []).map(String) : [],
    }
  })
}

/** Turn the Try it form's text inputs into typed arguments; empty optional values are left out. */
export function toArguments(rows: ParamRow[], values: Record<string, string>): Record<string, unknown> {
  const args: Record<string, unknown> = {}
  for (const r of rows) {
    const raw = values[r.name] ?? ''
    if (raw === '' && r.type !== 'boolean') continue
    if (r.type === 'number' || r.type === 'integer') {
      const n = Number(raw)
      args[r.name] = Number.isNaN(n) ? raw : n
    } else if (r.type === 'boolean') {
      if (raw === '') continue
      args[r.name] = raw === 'true'
    } else args[r.name] = raw
  }
  return args
}

/** Placeholders a template uses, e.g. "{{email}}" → ["email"]; secrets excluded. */
export function placeholders(...templates: (string | null | undefined)[]): string[] {
  const found = new Set<string>()
  for (const t of templates)
    for (const m of (t ?? '').matchAll(/\{\{\s*([a-zA-Z_][\w.]*)\s*\}\}/g))
      if (!m[1].startsWith('secrets.')) found.add(m[1])
  return [...found]
}
