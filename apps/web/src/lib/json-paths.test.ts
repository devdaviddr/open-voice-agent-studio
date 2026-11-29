import { describe, expect, it } from 'vitest'
import { jsonPaths } from './json-paths'

describe('jsonPaths', () => {
  it('lists leaf paths from a sample response', () => {
    // tools AC-6
    expect(jsonPaths({ slots: [{ start: '14:00', room: 2 }], ok: true, 'odd key': 'x', empty: [] })).toEqual([
      '$.slots[0].start',
      '$.slots[0].room',
      '$.ok',
      "$['odd key']",
      '$.empty',
    ])
    expect(jsonPaths('plain text')).toEqual(['$'])
  })
})
