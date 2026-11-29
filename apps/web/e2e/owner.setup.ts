import { expect, test as setup } from '@playwright/test'
import { OWNER } from './helpers.ts'

// Runs before every e2e test (project dependency): the first account owns the workspace, so
// create the fixed owner account first. On a reused stack it already exists.
setup('create the workspace owner', async ({ request, baseURL }) => {
  const res = await request.post('/api/v1/auth/signup', {
    headers: { origin: baseURL! },
    data: { email: OWNER.email, password: OWNER.password },
  })
  if (res.status() === 201) return
  const me = await request.post('/api/v1/auth/login', {
    headers: { origin: baseURL! },
    data: { email: OWNER.email, password: OWNER.password },
  })
  expect(me.ok(), 'the e2e owner account exists but cannot sign in: use a fresh stack').toBe(true)
})
