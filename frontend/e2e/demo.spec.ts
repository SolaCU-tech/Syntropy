import { expect, test } from '@playwright/test'

import { signIn, WS } from './helpers'

/**
 * The parts of the MVP demo (spec section 21) that run after activation: the starter sales
 * report on Home, "Who owes me the most?" through Ask, the Activity timeline and Settings.
 * Uploading a spreadsheet and the offline sale are covered by the live demo and offline.spec.
 * Ask answers come from AI_PROVIDER=demo (the Ask evaluation set's gold queries).
 */
test('Home, Ask, Activity and Settings for an owner', async ({ page }) => {
  await signIn(page)

  // A starter report is pinned on Home.
  await expect(page.getByRole('region', { name: 'Pinned reports' }).getByRole('link', { name: 'Sales summary' })).toBeVisible()

  // Ask from the top bar.
  await page.getByLabel('Ask a question').fill('Who owes me the most?')
  await page.getByLabel('Ask a question').press('Enter')
  await expect(page).toHaveURL(/\/ask\?/)
  await expect(page.getByRole('table')).toBeVisible()
  await expect(page.getByRole('button', { name: /Save as report/ })).toBeVisible()

  // Activity lists what happened, including the demo data.
  await page.goto(`${WS}/activity`)
  await expect(page.getByRole('heading', { name: 'Activity' })).toBeVisible()
  await expect(page.getByText(/Added (customer|sale|product)/).first()).toBeVisible()

  // Settings: members, the invite form and AI usage.
  await page.goto(`${WS}/settings`)
  await expect(page.getByRole('list', { name: 'Members' })).toContainText('owner', { ignoreCase: true })
  await expect(page.getByLabel('Invite by email')).toBeVisible()
  await expect(page.getByText('Questions asked today')).toBeVisible()
})
