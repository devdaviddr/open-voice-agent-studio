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

/** The callback's query (`connected`, or `connection_error` + `provider`), validated. */
export function connectionNotice(search: Record<string, unknown>): ConnectionNotice {
  const pick = (k: string) => (typeof search[k] === 'string' ? (search[k] as string) : undefined)
  const notice: ConnectionNotice = {}
  const connected = pick('connected')
  const error = pick('connection_error')
  const provider = pick('provider') ?? connected
  if (connected) notice.connected = connected
  if (error) notice.error = error.slice(0, 300)
  if (provider) notice.provider = provider
  return notice
}
