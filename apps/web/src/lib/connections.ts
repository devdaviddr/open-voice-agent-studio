/** What the OAuth callback sent back to /settings (integrations FR-2). */
export type ConnectionNotice = { provider?: string; connected?: string; error?: string }

/** "https://www.googleapis.com/auth/calendar.events" → "calendar.events". */
export function scopeLabel(scope: string): string {
  return scope.replace(/^https:\/\/www\.googleapis\.com\/auth\//, '')
}

/** Services covered by granted Google scopes, e.g. "Gmail, Calendar" (integrations spec §4). */
export function grantedServices(scopes: string[]): string {
  const names = new Set<string>()
  for (const s of scopes.map(scopeLabel)) {
    if (s.startsWith('gmail.')) names.add('Gmail')
    else if (s.startsWith('calendar')) names.add('Calendar')
  }
  return [...names].join(', ')
}

const PROVIDER_TITLES: Record<string, string> = { google: 'Google', notion: 'Notion' }

/** The OAuth callback sends a fixed code; only these are ever shown (never text from the link). */
const ERRORS: Record<string, (provider: string) => string> = {
  invalid: () => 'This sign-in link is invalid or has expired. Connect again.',
  used: () => 'This sign-in link was already used. Connect again.',
  foreign: () => 'This sign-in was started by someone else. Connect again.',
  not_owner: () => 'Only a workspace owner can connect a service.',
  expired: () => 'This sign-in link has expired. Connect again.',
  denied: (p) => `${p} did not grant access. Connect again and allow access.`,
  not_configured: (p) => `The ${p} OAuth app is not configured yet.`,
  refused: (p) => `${p} refused the sign-in. Check the OAuth app's client ID and secret, then connect again.`,
  unreachable: (p) => `Could not reach ${p}. Try connecting again.`,
}

export function connectionErrorMessage(code: string, provider?: string): string {
  const title = (provider && PROVIDER_TITLES[provider]) || 'The service'
  return (ERRORS[code] ?? (() => 'The sign-in did not complete. Connect again.'))(title)
}

/** The callback's query (`connected`, or `connection_error` + `provider`), validated. */
export function connectionNotice(search: Record<string, unknown>): ConnectionNotice {
  const pick = (k: string) => (typeof search[k] === 'string' ? (search[k] as string) : undefined)
  const notice: ConnectionNotice = {}
  const connected = pick('connected')
  const error = pick('connection_error')
  const provider = pick('provider') ?? connected
  if (connected && connected in PROVIDER_TITLES) notice.connected = connected
  if (provider && provider in PROVIDER_TITLES) notice.provider = provider
  // Keep the code (the search may be validated again); the page turns it into a message.
  if (error) notice.error = error in ERRORS ? error : 'unknown'
  return notice
}
