import { describe, expect, it } from 'vitest'
import { fromSchema, placeholders, toArguments, toSchema, type ParamRow } from './tool-params'

const rows: ParamRow[] = [
  { name: 'email', type: 'string', required: true, description: 'Caller email', options: [] },
  { name: 'count', type: 'integer', required: false, description: '', options: [] },
  { name: 'kind', type: 'enum', required: true, description: '', options: ['new', 'returning'] },
  { name: 'urgent', type: 'boolean', required: false, description: '', options: [] },
]

describe('tool parameters', () => {
  it('builds JSON Schema from the form and reads it back', () => {
    // tools AC-2
    const schema = toSchema(rows)
    expect(schema).toEqual({
      type: 'object',
      properties: {
        email: { type: 'string', description: 'Caller email' },
        count: { type: 'integer' },
        kind: { type: 'string', enum: ['new', 'returning'] },
        urgent: { type: 'boolean' },
      },
      required: ['email', 'kind'],
    })
    expect(fromSchema(schema)).toEqual(rows)
  })

  it('types Try it values and leaves out empty optional ones', () => {
    expect(toArguments(rows, { email: 'a@b.c', count: '3', kind: 'new', urgent: 'true' })).toEqual({
      email: 'a@b.c',
      count: 3,
      kind: 'new',
      urgent: true,
    })
    expect(toArguments(rows, { email: 'a@b.c', count: '' })).toEqual({ email: 'a@b.c' })
  })

  it('finds template placeholders but not secrets', () => {
    expect(placeholders('https://x/{{ id }}?q={{email}}', 'Bearer {{secrets.KEY}}', null)).toEqual([
      'id',
      'email',
    ])
  })
})
