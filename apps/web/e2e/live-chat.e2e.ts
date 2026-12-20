import { expect, test } from '@playwright/test'
import { newAgent, signUp } from './helpers.ts'

// live-chat AC-11 (T-7): publish and open chat, type a line, see the reply, see a details card and a
// show_card choices card, click a choice, see the next reply; and FR-16, the narrow layout.
test('chat view: publish, talk, cards, choice, narrow layout (live-chat AC-11, FR-16)', async ({
  page,
  baseURL,
}) => {
  await signUp(page)
  await newAgent(page, 'Chat Vets', 'Blank')
  const agentId = page.url().split('/').pop() ?? ''
  const headers = { origin: baseURL ?? '' }

  // The stub learns "my name is X" (set_variable) and "options" (show_card); both tools are listed
  // on the agent, with a variable to record into.
  const draft = await (await page.request.get(`/api/v1/agents/${agentId}/draft`)).json()
  draft.spec.tools = [
    { kind: 'builtin', name: 'set_variable' },
    { kind: 'builtin', name: 'show_card' },
  ]
  draft.spec.variables = [{ name: 'owner', type: 'string' }]
  const put = await page.request.put(`/api/v1/agents/${agentId}/draft`, { headers, data: draft })
  expect(put.ok()).toBe(true)
  await page.reload()

  await page.setViewportSize({ width: 1440, height: 900 })
  await page.getByRole('button', { name: 'Publish' }).click()
  await page.getByLabel('What changed?').fill('Chat ready')
  await page.getByRole('button', { name: 'Publish and open chat' }).click()
  await expect(page).toHaveURL(/\/chat$/)

  const box = page.getByRole('textbox', { name: 'Message' })
  const lines = page.getByRole('list', { name: 'Conversation' })
  await expect(box).toBeEnabled()

  // A typed turn, a reply, and a collected detail in the panel.
  await box.fill('Hi, my name is Dana')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(lines).toContainText('my name is Dana')
  await expect(lines).toContainText('From the tool')
  const details = page.getByRole('region', { name: 'What I know so far' })
  await expect(details).toContainText('owner')
  await expect(details).toContainText('Dana')

  // show_card: a choices card; clicking an option is the next turn.
  await box.fill('Show me the options')
  await page.getByRole('button', { name: 'Send' }).click()
  const card = page.getByRole('region', { name: 'Pick a day' })
  await expect(card).toBeVisible()
  await card.getByRole('button', { name: 'Tuesday' }).click()
  await expect(lines).toContainText('You said: Tuesday')
  await expect(page.getByRole('img', { name: /Ready|Speaking|Thinking/ })).toBeVisible()

  // Narrow: the panel goes under the chat and the orb shrinks into the header (FR-16).
  const wideOrb = await page.getByRole('img', { name: /Ready|Speaking|Thinking/ }).boundingBox()
  await page.setViewportSize({ width: 900, height: 900 })
  const narrowOrb = await page.getByRole('img', { name: /Ready|Speaking|Thinking/ }).boundingBox()
  expect(narrowOrb!.width).toBeLessThan(wideOrb!.width / 2)
  const chat = await lines.boundingBox()
  const panel = await page.getByRole('complementary', { name: 'What the agent is working on' }).boundingBox()
  expect(panel!.y).toBeGreaterThan(chat!.y)
  expect(panel!.x).toBeLessThan(chat!.x + chat!.width)

  // Each chat is an ordinary session (AC-12).
  await page.goto('/sessions')
  await expect(page.getByText('Chat Vets').first()).toBeVisible()
})
