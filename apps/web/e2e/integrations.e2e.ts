import { expect, test, type Page } from '@playwright/test'
import { newAgent, signInAsOwner, signUp } from './helpers.ts'

// The e2e stack's stub-llm plays Google and Notion (docker-compose.e2e.yml): its sign-in page
// approves at once and its Calendar answers like Google's. No real provider is ever called.

const GOOGLE_SECRET = 'e2e-google-client-secret'

async function ask(page: Page, text: string) {
  const panel = page.getByRole('complementary', { name: 'Assistant' })
  await panel.getByLabel('Message the assistant').fill(text)
  await panel.getByRole('button', { name: 'Send to the assistant' }).click()
  return panel
}

// integrations AC-7 (FR-7): configure the OAuth app, connect, add a Calendar template, choose the
// connection in the editor and try it.
test('connect Google in Settings and try a Calendar tool', async ({ page }) => {
  await signInAsOwner(page)
  await page.goto('/settings')

  await expect(page.getByLabel('Redirect URI')).toHaveValue(/\/api\/v1\/connections\/callback$/)
  const google = page.getByRole('region', { name: 'Google' })
  await google.getByLabel('Google client ID').fill('e2e-google-client')
  await google.getByLabel('Google client secret').fill(GOOGLE_SECRET)
  await google.getByRole('button', { name: 'Save Google app' }).click()
  await expect(page.getByText('Google OAuth app saved')).toBeVisible()
  await expect(google.getByLabel('Google client secret')).toHaveValue('')
  await expect(google.getByLabel('Google client secret')).toHaveAttribute(
    'placeholder',
    'Saved. Type to replace it.',
  )

  // Through the (fake) provider's consent and back to Settings via the API's callback.
  await google.getByRole('button', { name: /^(Connect|Reconnect) Google$/ }).click()
  await expect(page).toHaveURL(/\/settings(#connections)?$/)
  await expect(page.getByText('Google connected', { exact: true })).toBeVisible()
  await expect(google.getByText('connected', { exact: true })).toBeVisible()
  await expect(google.getByText(/Connected as ana@clinic\.example \(Gmail, Calendar\)/)).toBeVisible()
  await expect(google.getByRole('button', { name: 'Disconnect Google' })).toBeVisible()
  await expect(page.getByText(GOOGLE_SECRET)).toHaveCount(0)

  // The gallery card says which connection the template needs.
  await page.goto('/tools')
  await page.getByRole('button', { name: 'Add from gallery' }).first().click()
  const card = page.getByRole('button', { name: 'Google Calendar: Find free times' })
  await expect(card.getByText('Google connected', { exact: true })).toBeVisible()
  await card.click()
  await expect(page).toHaveURL(/\/tools\/[0-9a-f-]+$/)
  await expect(page.getByText('Set up Google Calendar: Find free times')).toBeVisible()
  await expect(page.getByLabel('URL')).toHaveValue('https://www.googleapis.com/calendar/v3/freeBusy')

  // Choose the connection in the editor: off, then back on Google.
  const picker = page.getByRole('combobox', { name: 'Sign in with' })
  await expect(picker).toHaveText(/Google \(ana@clinic\.example\)/)
  await picker.click()
  await page.getByRole('option', { name: 'No connection' }).click()
  await expect(picker).toHaveText(/No connection/)
  await picker.click()
  await page.getByRole('option', { name: /^Google/ }).click()
  await expect(picker).toHaveText(/Google \(ana@clinic\.example\)/)
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()

  await page.getByLabel('time_min *').fill('2026-12-01T09:00:00+11:00')
  await page.getByLabel('time_max *').fill('2026-12-01T17:00:00+11:00')
  await page.getByLabel('time_zone *').fill('Australia/Melbourne')
  await page.getByRole('button', { name: 'Run' }).click()
  await expect(page.getByText('"kind": "calendar#freeBusy"')).toBeVisible()
  await expect(page.getByText('"busy": [').first()).toBeVisible()
  // The request carried the connection's token; the studio only shows it masked.
  await page.getByText('Request (secrets hidden)').click()
  await expect(page.getByText('Bearer [secret:connection:google]')).toBeVisible()
  await expect(page.getByText(/fake-access-/)).toHaveCount(0)
})

// integrations AC-9 (FR-9): a proposal whose tools use an unconnected provider says so and
// offers Connect to the owner, which leads to Settings → Connections.
test('an assistant proposal needing Notion offers Connect', async ({ page }) => {
  await signInAsOwner(page)
  await newAgent(page, 'Notion logger', 'Dental receptionist')
  await page.getByRole('button', { name: 'Assistant' }).click()
  const panel = await ask(page, 'Log each call in Notion')
  const card = panel.getByRole('group', { name: 'Proposed changes' })
  await expect(card.getByText('Notion is not connected yet.')).toBeVisible()
  const connect = card.getByRole('button', { name: 'Connect Notion' })
  await expect(connect).toBeVisible()
  await expect(card.getByRole('button', { name: 'Accept' })).toBeVisible()

  // No Notion OAuth app is saved in this workspace, so Connect opens Settings to set one up.
  await connect.click()
  await expect(page).toHaveURL(/\/settings#connections$/)
  const notion = page.getByRole('region', { name: 'Notion' })
  await expect(notion.getByText('not connected')).toBeVisible()
  await expect(notion.getByLabel('Notion client ID')).toBeVisible()
})

// integrations AC-9: members see what is missing but are sent to the owner.
test('a member sees what a proposal needs connected, without Connect', async ({ page }) => {
  await signUp(page)
  await newAgent(page, 'Member logger', 'Dental receptionist')
  await page.getByRole('button', { name: 'Assistant' }).click()
  const panel = await ask(page, 'Log each call in Notion')
  const card = panel.getByRole('group', { name: 'Proposed changes' })
  await expect(card.getByText(/Notion is not connected yet\. Ask the workspace owner/)).toBeVisible()
  await expect(card.getByRole('button', { name: 'Connect Notion' })).toHaveCount(0)
})
