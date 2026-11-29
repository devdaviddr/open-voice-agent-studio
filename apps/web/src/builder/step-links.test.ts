import { describe, expect, it } from 'vitest'
import { stepLinks } from './step-links'

describe('stepLinks', () => {
  it('turns [[id]] and [[Label]] into step links and keeps the rest as text', () => {
    // builder-assistant AC-8
    const labels = { triage: 'Triage', 'ast-billing': 'Billing' }
    expect(stepLinks('Calls start in [[triage]], then [[billing]] or [[nowhere]].', labels)).toEqual([
      { text: 'Calls start in ' },
      { nodeId: 'triage', label: 'Triage' },
      { text: ', then ' },
      { nodeId: 'ast-billing', label: 'Billing' },
      { text: ' or ' },
      { text: 'nowhere' },
      { text: '.' },
    ])
    expect(stepLinks('No links here.', labels)).toEqual([{ text: 'No links here.' }])
  })
})
