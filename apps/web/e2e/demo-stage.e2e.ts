import { expect, test } from '@playwright/test'
import { newAgent, signUp } from './helpers.ts'

// Demo stage AC-13 (T-8, #208): on the stub LLM, with the stub's fake Kokoro and Whisper, start a
// simulated call, open the stage, see both sides and a line, switch to the flow, see the active
// step, press Stop. FR-16: the open stage polls the session every 500 ms (the console's is 2 s).
// Chrome hides its WebRTC host address behind an mDNS .local name, which the runtime container
// can't resolve; show the real address so the voice call connects to the runtime in Docker.
test.use({ launchOptions: { args: ['--disable-features=WebRtcHideLocalIpsWithMdns'] } })

test('demo stage: watch a simulated call side by side and in the flow, then stop it', async ({
  page,
  baseURL,
}) => {
  await signUp(page)
  await newAgent(page, 'E2E Stage', 'Blank')
  const agentId = page.url().split('/').pop() ?? ''

  // A scripted caller to play (the picker lists the agent's scenarios).
  const res = await page.request.post(`/api/v1/agents/${agentId}/scenarios`, {
    headers: { origin: baseURL ?? '' },
    data: {
      name: 'Book a visit',
      caller: {
        kind: 'scripted',
        turns: ['I would like to book a visit', 'Tuesday works for me', 'Thanks, goodbye'],
      },
    },
  })
  expect(res.ok()).toBe(true)
  await page.reload()

  await page.getByRole('button', { name: 'Test', exact: true }).click()
  const console = page.getByRole('complementary', { name: 'Test console' })
  await console.getByRole('button', { name: 'Voice', exact: true }).click()
  await console.getByRole('button', { name: 'Simulate a caller' }).click()
  await console.getByRole('button', { name: 'Demo stage' }).click()

  const stage = page.getByRole('region', { name: 'Demo stage' })
  await expect(stage).toBeVisible()

  // Side by side: both speakers, and the caller's first line and the agent's answer.
  await expect(stage.getByRole('region', { name: 'Book a visit' })).toBeVisible()
  await expect(stage.getByRole('region', { name: 'E2E Stage' })).toBeVisible()
  const conversation = stage.getByRole('list', { name: 'Conversation' })
  await expect(conversation.getByText('I would like to book a visit', { exact: true })).toBeVisible({
    timeout: 45_000,
  })
  await expect(conversation.getByText(/You said:/).first()).toBeVisible({ timeout: 45_000 })

  // FR-16: with the stage open the session detail is polled about every 500 ms.
  const polls: number[] = []
  const onRequest = (r: { method: () => string; url: () => string }) => {
    if (r.method() === 'GET' && /\/api\/v1\/sessions\/[0-9a-f-]+$/.test(r.url())) polls.push(Date.now())
  }
  page.on('request', onRequest)
  await page.waitForTimeout(3000)
  page.off('request', onRequest)
  expect(polls.length).toBeGreaterThanOrEqual(4) // 2 s polling would give at most 2

  // Flow layout: the live flow with the active step.
  await stage.getByRole('button', { name: 'Flow (2)' }).click()
  const flow = stage.getByRole('group', { name: 'Agent flow' })
  await expect(flow).toBeVisible()
  await expect(flow.getByLabel(/^Active in test:/)).toBeVisible({ timeout: 30_000 })

  // Stop ends the call from the stage.
  await stage.getByRole('button', { name: 'Stop the call' }).click()
  await expect(console.getByText('Simulated call stopped.')).toBeVisible()
})
