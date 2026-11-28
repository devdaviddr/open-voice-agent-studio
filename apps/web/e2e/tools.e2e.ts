import { expect, test } from '@playwright/test'
import { signInAsOwner } from './helpers.ts'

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
