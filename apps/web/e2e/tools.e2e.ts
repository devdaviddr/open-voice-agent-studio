import { expect, test } from '@playwright/test'
import { newAgent, saved, say, signInAsOwner } from './helpers.ts'

// spec/tools AC-1, AC-2, AC-3: a secret, a tool built in the form, Try it with the secret masked.
test('store a secret, build a tool and try it', async ({ page }) => {
  await signInAsOwner(page)

  await page.goto('/settings')
  await page.getByLabel('Name', { exact: true }).fill('E2E_KEY')
  await page.getByLabel('Value').fill('sk-e2e-hidden-value')
  await page.getByRole('button', { name: 'Add secret' }).click()
  await expect(page.getByText('E2E_KEY', { exact: true })).toBeVisible()
  await expect(page.getByText('sk-e2e-hidden-value')).toHaveCount(0)

  await page.goto('/tools')
  await page.getByRole('button', { name: 'New tool' }).click()
  await expect(page).toHaveURL(/\/tools\/[0-9a-f-]+$/)
  await page.getByLabel('Name', { exact: true }).fill('find_slots')
  await page.getByLabel('When to use it').fill('Find free appointment slots.')
  await page.getByRole('button', { name: 'Add parameter' }).click()
  await page.getByLabel('Parameter name').fill('email')
  await page.getByLabel('URL').fill('http://stub-llm:8200/echo?email={{email}}')
  await page.getByRole('button', { name: 'Add header' }).click()
  await page.getByLabel('Header name').fill('Authorization')
  await page.getByLabel('Value of Authorization').fill('Bearer {{secrets.E2E_KEY}}')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()

  await page.getByLabel('email *').fill('ana@example.com')
  await page.getByRole('button', { name: 'Run' }).click()
  await expect(page.getByText('"start": "2026-12-01T14:00"')).toBeVisible()
  // The service received the real key; the studio only ever shows it masked.
  await expect(page.getByText('"authorization": "Bearer [secret:E2E_KEY]"')).toBeVisible()
  await expect(page.getByText('"email": "ana@example.com"')).toBeVisible()
  await expect(page.getByText('sk-e2e-hidden-value')).toHaveCount(0)
  await page.getByRole('button', { name: 'Keep as sample' }).click()

  await page.goto('/tools')
  const row = page.getByRole('row', { name: /find_slots/ })
  await expect(row.getByText('tried')).toBeVisible()
  await expect(row.getByText('GET stub-llm:8200')).toBeVisible()
})

// spec/tools AC-5, AC-9, AC-12: the agent calls an attached tool in the console, then the mock.
test('the agent calls an attached tool, live and then mocked', async ({ page }) => {
  await signInAsOwner(page)
  await page.goto('/tools')
  await page.getByRole('button', { name: 'New tool' }).click()
  await expect(page).toHaveURL(/\/tools\/[0-9a-f-]+$/)
  const toolUrl = page.url()
  await page.getByLabel('Name', { exact: true }).fill('agent_slots')
  await page.getByLabel('When to use it').fill('Find free slots for a caller.')
  await page.getByRole('button', { name: 'Add parameter' }).click()
  await page.getByLabel('Parameter name').fill('email')
  await page.getByLabel('URL').fill('http://stub-llm:8200/echo?email={{email}}')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()

  await page.goto('/agents')
  await newAgent(page, 'Tool agent', 'Blank')
  await page.getByRole('checkbox', { name: /agent_slots/ }).click()
  await saved(page)

  const panel = page.getByRole('complementary', { name: 'Test console' })
  const talk = async () => {
    await page.getByRole('button', { name: 'Test' }).click()
    await panel.getByRole('button', { name: 'Start session' }).click()
    await say(page, 'Any slots for ana@example.com?')
    await expect(panel.getByText(/^From the tool:/)).toBeVisible()
    await expect(panel.getByText('agent_slots', { exact: true })).toBeVisible()
    await expect(panel.getByText(/^200 · \d+ ms$/)).toBeVisible()
  }
  await talk()
  await expect(panel.getByText(/ana@example.com/).first()).toBeVisible()
  await expect(panel.getByText('mock', { exact: true })).toHaveCount(0)
  await panel.getByRole('button', { name: 'End session' }).click()
  const editorPath = new URL(toolUrl).pathname
  const agentPath = new URL(page.url()).pathname

  // Turn the mock on: the next console session never reaches the service.
  await page.goto(editorPath)
  await page.getByRole('switch', { name: 'Use the mock in console tests' }).click()
  await page.getByLabel('Body (JSON)').fill('{"slots": ["mocked-slot"]}')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()
  await page.goto(agentPath)
  await talk()
  await expect(panel.getByText('mock', { exact: true })).toBeVisible()
  await expect(panel.getByText(/^From the tool:.*mocked-slot/)).toBeVisible()
})

// spec/tools AC-7: a confirm-first tool only runs after the caller says yes.
test('a confirm-first tool waits for the caller', async ({ page }) => {
  await signInAsOwner(page)
  await page.goto('/tools')
  await page.getByRole('button', { name: 'New tool' }).click()
  await expect(page).toHaveURL(/\/tools\/[0-9a-f-]+$/)
  await page.getByLabel('Name', { exact: true }).fill('book_slot')
  await page.getByLabel('When to use it').fill('Book a slot for the caller.')
  await page.getByRole('button', { name: 'Add parameter' }).click()
  await page.getByLabel('Parameter name').fill('email')
  await page.getByLabel('URL').fill('http://stub-llm:8200/echo?email={{email}}')
  await page.getByRole('switch', { name: /Confirm first/ }).click()
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByText('Saved', { exact: true })).toBeVisible()

  await page.goto('/agents')
  await newAgent(page, 'Booking agent', 'Blank')
  await page.getByRole('checkbox', { name: /book_slot/ }).click()
  await saved(page)
  const panel = page.getByRole('complementary', { name: 'Test console' })
  await page.getByRole('button', { name: 'Test' }).click()
  await panel.getByRole('button', { name: 'Start session' }).click()

  await say(page, 'Please book a slot for ana@example.com')
  await expect(
    panel.getByText(/book_slot waits for the caller's yes \(email: ana@example.com\)/),
  ).toBeVisible()
  await expect(panel.getByText(/^From the tool:.*needs_confirmation/)).toBeVisible()
  await expect(panel.getByText(/^200 · \d+ ms$/)).toHaveCount(0)

  await say(page, 'Yes, book the slot for ana@example.com')
  await expect(panel.getByText(/^200 · \d+ ms$/)).toBeVisible()
  await expect(panel.getByText(/^From the tool:.*"ok": true/)).toBeVisible()
})

// spec/tools AC-4: start a tool from the gallery and follow its setup checklist.
test('add a tool from the gallery and set it up', async ({ page }) => {
  await signInAsOwner(page)
  await page.goto('/tools')
  await page.getByRole('button', { name: 'Add from gallery' }).first().click()
  await page.getByRole('button', { name: 'Slack: Post to a channel' }).click()
  await expect(page).toHaveURL(/\/tools\/[0-9a-f-]+$/)
  const toolPath = new URL(page.url()).pathname
  await expect(page.getByText('Set up Slack: Post to a channel')).toBeVisible()
  const secretRow = page.getByRole('listitem').filter({ hasText: 'SLACK_WEBHOOK_PATH' })
  await expect(secretRow.getByText('missing')).toBeVisible()
  await expect(page.getByLabel('URL')).toHaveValue(
    'https://hooks.slack.com/services/{{secrets.SLACK_WEBHOOK_PATH}}',
  )

  await page.goto('/settings')
  await page.getByLabel('Name', { exact: true }).fill('SLACK_WEBHOOK_PATH')
  await page.getByLabel('Value').fill('T000/B000/e2e')
  await page.getByRole('button', { name: 'Add secret' }).click()
  await expect(page.getByText('SLACK_WEBHOOK_PATH', { exact: true })).toBeVisible()

  await page.goto(toolPath)
  await expect(
    page.getByRole('listitem').filter({ hasText: 'SLACK_WEBHOOK_PATH' }).getByText('set'),
  ).toBeVisible()
  await page.goto('/tools')
  const row = page.getByRole('row', { name: /slack_post_message/ })
  await expect(row.getByText('no calls')).toBeVisible()
})
