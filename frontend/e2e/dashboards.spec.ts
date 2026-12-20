import { expect, test } from '@playwright/test'

import { signIn, unique, WS } from './helpers'

// A custom dashboard (FR-24): reports on a grid with one date range.
test.use({ viewport: { width: 1280, height: 1000 } })

test('make a dashboard, add reports, move one and keep the layout', async ({ page }) => {
  await signIn(page)
  await page.goto(`${WS}/reports`)
  await page.getByRole('button', { name: 'New dashboard' }).click()
  const name = unique('Monday')
  await page.getByLabel('Dashboard name').fill(name)
  await page.getByRole('button', { name: 'Create' }).click()
  await expect(page.getByRole('heading', { name })).toBeVisible()

  await page.getByRole('button', { name: 'Arrange' }).click()
  const picker = page.getByLabel('Report to add')
  const options = await picker.locator('option').allTextContents()
  const [first, second] = options.slice(1, 3)
  for (const title of [first, second]) {
    await picker.selectOption({ label: title })
    await page.getByRole('button', { name: 'Add', exact: true }).click()
  }
  const tiles = page.locator('.react-grid-item')
  await expect(tiles).toHaveCount(2)

  // Drag the second report up beside the first.
  const box = await tiles.nth(1).boundingBox()
  const grid = await page.locator('.react-grid-layout').boundingBox()
  if (!box || !grid) throw new Error('no layout')
  await page.mouse.move(box.x + box.width / 2, box.y + 60)
  await page.mouse.down()
  await page.mouse.move(grid.x + grid.width * 0.75, grid.y + 20, { steps: 12 })
  await page.mouse.up()
  await page.getByRole('button', { name: 'Save layout' }).click()
  await expect(page.getByRole('button', { name: 'Arrange' })).toBeVisible()

  await page.getByLabel('Date range').selectOption('last_month')
  await page.reload()
  await expect(page.getByLabel('Date range')).toHaveValue('last_month')
  const after = page.locator('.react-grid-item')
  await expect(after).toHaveCount(2)
  const [a, b] = [await after.nth(0).boundingBox(), await after.nth(1).boundingBox()]
  expect(a && b && Math.abs(a.y - b.y) < 5).toBe(true) // side by side after the reload
  await expect(page.getByText("This report couldn't run just now.")).toHaveCount(0)
})
