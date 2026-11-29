import { describe, expect, it } from 'vitest'
import { isConnectionProvider } from './connections'

// integrations AC-13 (FR-13): a proposal that needs Obsidian keeps it in its list, so the card
// offers Connect Obsidian as it does for Google and Notion.
describe('isConnectionProvider', () => {
  it('accepts every provider the studio knows', () => {
    expect(['google', 'notion', 'obsidian'].filter(isConnectionProvider)).toEqual([
      'google',
      'notion',
      'obsidian',
    ])
  })

  it('drops anything else', () => {
    expect(['slack', '', 1, null, 'toString'].filter(isConnectionProvider)).toEqual([])
  })
})
