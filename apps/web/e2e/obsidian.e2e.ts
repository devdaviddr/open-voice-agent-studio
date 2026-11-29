import { expect, test, type Page } from '@playwright/test'
import { newAgent, signInAsOwner } from './helpers.ts'

// The e2e stack's stub-llm also plays Obsidian's Local REST API plugin (docker-compose.e2e.yml):
// the API reaches it as http://stub-llm:8200, a host listed in OVAS_TOOL_ALLOWED_HOSTS, so the
// owner may save it over plain http. No real Obsidian is ever called.

const OBSIDIAN_URL = 'http://stub-llm:8200'
const OBSIDIAN_KEY = 'fake-obsidian-api-key' // what services/api/tests/fake_provider.py accepts

async function ask(page: Page, text: string) {
  const panel = page.getByRole('complementary', { name: 'Assistant' })
  await panel.getByLabel('Message the assistant').fill(text)
  await panel.getByRole('button', { name: 'Send to the assistant' }).click()
  return panel
}

/** Start from "not connected", also on a reused stack. */
async function forgetObsidian(page: Page, baseURL: string | undefined) {
  await page.request.delete('/api/v1/connections/obsidian', { headers: { origin: baseURL ?? '' } })
}

// integrations AC-13 (FR-13): with the stub LLM, "append each call to my daily note" proposes the
// Obsidian template and, while Obsidian is not connected, offers Connect, which opens Settings.
test('an assistant proposal for the daily note offers Connect Obsidian', async ({ page, baseURL }) => {
  await signInAsOwner(page)
  await forgetObsidian(page, baseURL)
  await newAgent(page, 'Daily note logger', 'Dental receptionist')
  await page.getByRole('button', { name: 'Assistant' }).click()
  const panel = await ask(page, 'Append each call to my daily note')
  const card = panel.getByRole('group', { name: 'Proposed changes' })
  await expect(card.getByText('Obsidian is not connected yet.')).toBeVisible()
  await expect(card.getByRole('button', { name: 'Accept' })).toBeVisible()
  await card.getByRole('button', { name: 'Connect Obsidian' }).click()
  await expect(page).toHaveURL(/\/settings#connections$/)
  const obsidian = page.getByRole('region', { name: 'Obsidian' })
  await expect(obsidian.getByText('not connected')).toBeVisible()
  await expect(obsidian.getByLabel('Obsidian address')).toBeVisible()
})

// integrations AC-13 (FR-10, FR-13): the owner saves and tests Obsidian, then adds templates from
// the gallery and tries them against the fake plugin.
test('connect Obsidian in Settings and try its templates', async ({ page, baseURL }) => {
  await signInAsOwner(page)
  await forgetObsidian(page, baseURL)
  await page.goto('/settings')

  const obsidian = page.getByRole('region', { name: 'Obsidian' })
  await expect(obsidian.getByText('not connected')).toBeVisible()
  await obsidian.getByLabel('Obsidian address').fill(OBSIDIAN_URL)
  await obsidian.getByLabel('Obsidian API key').fill('not-the-key')
  await obsidian.getByRole('button', { name: 'Save Obsidian' }).click()
  await expect(page.getByText('Obsidian saved')).toBeVisible()
  await expect(obsidian.getByLabel('Obsidian API key')).toHaveValue('')

  // A wrong key: the plugin answers but does not accept it.
  await obsidian.getByRole('button', { name: 'Test Obsidian' }).click()
  await expect(obsidian.getByRole('status')).toHaveText(/did not accept the API key/)

  await obsidian.getByLabel('Obsidian API key').fill(OBSIDIAN_KEY)
  await obsidian.getByRole('button', { name: 'Save Obsidian' }).click()
  await expect(obsidian.getByLabel('Obsidian API key')).toHaveAttribute(
    'placeholder',
    'Saved. Type to replace it.',
  )
  await obsidian.getByRole('button', { name: 'Test Obsidian' }).click()
  await expect(obsidian.getByRole('status')).toHaveText('Connected (vault reachable).')
  await expect(obsidian.getByText('connected', { exact: true })).toBeVisible()
  await expect(page.getByText(OBSIDIAN_KEY)).toHaveCount(0)

  // Append to today's daily note from the gallery.
  await page.goto('/tools')
  await page.getByRole('button', { name: 'Add from gallery' }).first().click()
  const daily = page.getByRole('button', { name: "Obsidian: Append to today's daily note" })
  await expect(daily.getByText('Obsidian connected', { exact: true })).toBeVisible()
  await daily.click()
  await expect(page).toHaveURL(/\/tools\/[0-9a-f-]+$/)
  await expect(page.getByLabel('URL')).toHaveValue('{{connection.base_url}}/periodic/daily/')
  await expect(page.getByRole('combobox', { name: 'Sign in with' })).toHaveText(/Obsidian/)
  await page.getByLabel('text *').fill('E2E call from Ana Lee')
  await page.getByRole('button', { name: 'Run' }).click()
  await expect(page.getByText('204', { exact: true })).toBeVisible()
  await page.getByText('Request (secrets hidden)').click()
  await expect(page.getByText(`POST ${OBSIDIAN_URL}/periodic/daily/`)).toBeVisible()
  await expect(page.getByText('Bearer [secret:connection:obsidian]')).toBeVisible()
  await expect(page.getByText(OBSIDIAN_KEY)).toHaveCount(0)

  // Search finds what was just appended.
  await page.goto('/tools')
  await page.getByRole('button', { name: 'Add from gallery' }).first().click()
  await page.getByRole('button', { name: 'Obsidian: Search notes' }).click()
  await expect(page).toHaveURL(/\/tools\/[0-9a-f-]+$/)
  await page.getByLabel('query *').fill('E2E call from Ana')
  await page.getByRole('button', { name: 'Run' }).click()
  await expect(page.getByText('"filename": "Daily/2026-11-29.md"')).toBeVisible()

  // Disconnect forgets the key.
  await page.goto('/settings')
  await page
    .getByRole('region', { name: 'Obsidian' })
    .getByRole('button', { name: 'Disconnect Obsidian' })
    .click()
  await expect(page.getByText('Obsidian disconnected')).toBeVisible()
  await expect(page.getByRole('region', { name: 'Obsidian' }).getByText('not connected')).toBeVisible()
})
