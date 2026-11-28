import { expect, test, type Page } from '@playwright/test'
import { newAgent, saved, signUp } from './helpers.ts'

const agentId = (page: Page) => new URL(page.url()).pathname.split('/').pop()!
const draft = async (page: Page) => (await page.request.get(`/api/v1/agents/${agentId(page)}/draft`)).json()

async function ask(page: Page, text: string) {
  const panel = page.getByRole('complementary', { name: 'Assistant' })
  await panel.getByLabel('Message the assistant').fill(text)
  await panel.getByRole('button', { name: 'Send to the assistant' }).click()
  return panel
}

// builder-assistant AC-3: proposals are ghosts until accepted; accept is one undo step; reject.
test('review, accept, undo and reject assistant proposals', async ({ page }) => {
  await signUp(page)
  await newAgent(page, 'Assisted receptionist', 'Dental receptionist')
  await page.getByRole('button', { name: 'Assistant' }).click()
  const before = await draft(page)

  const panel = await ask(page, 'Please also collect their email')
  const card = panel.getByRole('group', { name: 'Proposed changes' })
  await expect(card.getByText('Added variable caller.email')).toBeVisible()
  await expect(
    page.locator('.react-flow__node.ovas-ghost-changed', { hasText: 'Collect details' }),
  ).toHaveCount(1)
  expect((await draft(page)).revision).toBe(before.revision) // nothing changed yet

  await card.getByRole('button', { name: 'Accept' }).click()
  await expect(page.getByText('Applied. Undo reverts it.')).toBeVisible()
  await saved(page)
  await expect.poll(async () => (await draft(page)).revision).toBe(before.revision + 1)
  const accepted = await draft(page)
  expect(accepted.spec.variables.map((v: { name: string }) => v.name)).toContain('caller.email')
  await expect(page.locator('.react-flow__node[class*="ovas-ghost"]')).toHaveCount(0)

  await page.getByRole('button', { name: 'Undo' }).click()
  await saved(page)
  await expect
    .poll(async () => (await draft(page)).spec.variables.map((v: { name: string }) => v.name))
    .not.toContain('caller.email')

  const nodes = page.locator('.react-flow__node')
  const count = await nodes.count()
  await ask(page, 'Add a step called Billing')
  await expect(page.locator('.react-flow__node.ovas-ghost-added', { hasText: 'Billing' })).toHaveCount(1)
  await panel.getByRole('group', { name: 'Proposed changes' }).getByRole('button', { name: 'Reject' }).click()
  await expect(page.locator('.react-flow__node.ovas-ghost-added')).toHaveCount(0)
  await expect(nodes).toHaveCount(count)
})

// builder-assistant AC-5: a hand edit while a proposal is open makes it out of date.
test('a proposal goes out of date when the draft is edited by hand', async ({ page }) => {
  await signUp(page)
  await newAgent(page, 'Stale check', 'Dental receptionist')
  await page.getByRole('button', { name: 'Assistant' }).click()
  const panel = await ask(page, 'Add a step called Refunds')
  await expect(panel.getByRole('group', { name: 'Proposed changes' })).toBeVisible()

  await panel.getByRole('button', { name: 'Close assistant' }).click()
  await page.locator('.react-flow__node', { hasText: 'Triage' }).first().click()
  await page.getByLabel('Label').fill('Triage desk')
  await saved(page)

  await page.getByRole('button', { name: 'Assistant' }).click()
  const card = page
    .getByRole('complementary', { name: 'Assistant' })
    .getByRole('group', { name: 'Proposed changes' })
  await expect(card.getByText('out of date')).toBeVisible()
  await expect(card.getByRole('button', { name: 'Redo it on the current draft' })).toBeVisible()
  await expect(card.getByRole('button', { name: 'Accept' })).toHaveCount(0)
})
