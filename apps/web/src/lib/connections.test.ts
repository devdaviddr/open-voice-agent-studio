import { describe, expect, it } from 'vitest'
import { connectionNotice, grantedServices, scopeLabel } from './connections'

// integrations AC-2 (FR-2): Settings shows the connected account and its granted scopes.
describe('connection scopes', () => {
  it('shortens Google scope URLs', () => {
    expect(scopeLabel('https://www.googleapis.com/auth/gmail.send')).toBe('gmail.send')
    expect(scopeLabel('openid')).toBe('openid')
  })

  it('names the services the scopes cover, once each', () => {
    expect(
      grantedServices([
        'https://www.googleapis.com/auth/gmail.send',
        'https://www.googleapis.com/auth/gmail.readonly',
        'https://www.googleapis.com/auth/calendar.events',
        'openid',
        'email',
      ]),
    ).toBe('Gmail, Calendar')
    expect(grantedServices([])).toBe('')
  })
})

// integrations AC-2: the callback comes back to /settings?connected=… or ?connection_error=….
describe('connectionNotice', () => {
  it('reads a successful sign-in', () => {
    expect(connectionNotice({ connected: 'google' })).toEqual({ connected: 'google', provider: 'google' })
  })

  it('reads a refused sign-in and ignores anything that is not text', () => {
    expect(connectionNotice({ connection_error: 'Used already.', provider: 'notion' })).toEqual({
      error: 'Used already.',
      provider: 'notion',
    })
    expect(connectionNotice({ connected: 1, connection_error: ['x'] })).toEqual({})
  })
})
