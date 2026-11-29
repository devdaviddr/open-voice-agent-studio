import { expect, test } from '@playwright/test'
import { saved, signUp } from './helpers.ts'

// builder-assistant AC-1, AC-2: Describe it → interview with "You decide" → plan → build → accept.
test('describe an agent, answer the interview, build it', async ({ page }) => {
  await signUp(page)
  await page.getByRole('button', { name: 'New agent' }).first().click()
  await page.getByLabel('Name').fill('Physio desk')
  await page.getByText('Describe it', { exact: true }).click()
  await page
    .getByLabel('What should it do?')
    .fill('A receptionist for my physio clinic that books appointments.')
  await page.getByRole('button', { name: 'Create agent' }).click()
  await expect(page).toHaveURL(/\/agents\/[0-9a-f-]+$/)

  const panel = page.getByRole('complementary', { name: 'Assistant' })
  await expect(panel.getByText('A receptionist for my physio clinic that books appointments.')).toBeVisible()
  await expect(panel.getByText('Who will call this agent?')).toBeVisible()
  await panel.getByRole('button', { name: 'You decide' }).click()
  await expect(panel.getByText('What should it help them do?')).toBeVisible()
  await panel.getByRole('button', { name: 'You decide' }).click()

  const plan = panel.getByRole('group', { name: 'Plan' })
  await expect(plan.getByText('Greet · Book a visit')).toBeVisible()
  await expect(panel.getByRole('group', { name: 'Proposed changes' })).toHaveCount(0) // nothing before the plan
  await plan.getByRole('button', { name: 'Build it' }).click()

  const card = panel.getByRole('group', { name: 'Proposed changes' })
  await expect(card.getByText("Added Agent step 'Book a visit'")).toBeVisible()
  await expect(page.locator('.react-flow__node.ovas-ghost-added', { hasText: 'Book a visit' })).toHaveCount(1)
  await card.getByRole('button', { name: 'Accept' }).click()
  await saved(page)
  await expect(page.locator('.react-flow__node', { hasText: 'Book a visit' })).toHaveCount(1)
})

// builder-assistant AC-8: explain names the steps as links that select them.
test('explain the flow with links to its steps', async ({ page }) => {
  await signUp(page)
  await page.getByRole('button', { name: 'New agent' }).first().click()
  await page.getByLabel('Name').fill('Explained')
  await page.getByText('Dental receptionist', { exact: true }).click()
  await page.getByRole('button', { name: 'Create agent' }).click()
  await saved(page)
  await page.getByRole('button', { name: 'Assistant' }).click()
  const panel = page.getByRole('complementary', { name: 'Assistant' })
  await panel.getByRole('button', { name: 'Explain' }).click()
  const link = panel.getByRole('button', { name: 'Collect details' })
  await expect(link).toBeVisible()
  await expect(panel.getByRole('button', { name: 'Triage' })).toBeVisible()
  await link.click()
  await expect(page.locator('.react-flow__node.selected', { hasText: 'Collect details' })).toHaveCount(1)
})
