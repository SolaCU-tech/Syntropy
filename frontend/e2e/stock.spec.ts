import { expect, test } from '@playwright/test'

import { signIn, unique, WS } from './helpers'

// ADR-29: In stock is worked out from the last stock count and the sales recorded since.
test('a sale takes stock away and a new count starts again', async ({ page }) => {
  await signIn(page)
  const product = unique('Semovita bag')

  await page.goto(`${WS}/forms/products`)
  await expect(page.getByLabel(/^In stock/)).toHaveCount(0)
  await page.getByLabel(/Name/).fill(product)
  await page.getByLabel(/Category/).selectOption('provisions')
  await page.getByLabel(/Unit price/).fill('8000')
  await page.getByLabel(/^Stock count/).fill('10')
  await page.getByRole('button', { name: 'Save product' }).click()
  await expect(page.getByText('Product saved.')).toBeVisible()

  await page.goto(`${WS}/forms/sales`)
  await page.getByRole('combobox', { name: /Product/ }).fill(product)
  await page.getByRole('option', { name: product, exact: true }).click()
  await page.getByLabel(/Quantity/).fill('3')
  await page.getByLabel(/Unit price/).fill('8000')
  await page.getByLabel(/^Total/).fill('24000')
  await page.getByRole('button', { name: 'Save sale' }).click()
  await expect(page.getByText('Sale saved.')).toBeVisible()

  await page.goto(`${WS}/tables/products`)
  await page.getByRole('searchbox').fill(product)
  // In stock is its own column in the table, right after the name.
  const headers = page.getByRole('columnheader')
  await expect(headers.nth(1)).toHaveText(/In stock/)
  await page.getByRole('link', { name: product }).first().click()
  const inStock = page.locator('dl > div').filter({ has: page.getByText('In stock', { exact: true }) })
  await expect(inStock).toContainText('7')
  await expect(inStock).toContainText('Worked out')

  // Counted the shelves: 9 left. The form starts at what's in stock now.
  await page.getByRole('link', { name: 'Edit' }).click()
  await expect(page.getByLabel(/^Stock count/)).toHaveValue('7')
  await page.getByLabel(/^Stock count/).fill('9')
  await page.getByRole('button', { name: 'Save' }).click()
  await expect(page).not.toHaveURL(/\/edit$/)
  await expect(inStock).toContainText('9')
})
