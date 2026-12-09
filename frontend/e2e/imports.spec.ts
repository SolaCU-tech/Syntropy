import { expect, test } from '@playwright/test'

import { signIn, unique, WS } from './helpers'

/**
 * Imports after setup (spec section 15): add a sales file, check the guessed table and
 * columns, decide a name that doesn't match, import, and see it in the history.
 */
test('add a sales file and bring its rows in', async ({ page }) => {
  await signIn(page)
  const note = unique('e2e import')
  const newCustomer = unique('Customer')
  const csv = [
    'Date,Customer,Item,Qty,Price,Amount,Paid,Notes',
    `25/12/2026,Adaeze Okafor,Rice 50kg,1,80000,80000,80000,${note}`,
    `26/12/2026,${newCustomer},Rice 50kg,2,80000,160000,0,${note}`,
  ].join('\n')

  await page.goto(`${WS}/imports`)
  await expect(page.getByRole('heading', { name: 'Imports' })).toBeVisible()
  await page.getByLabel('Choose a CSV or Excel file').setInputFiles({ name: 'december.csv', mimeType: 'text/csv', buffer: Buffer.from(csv) })

  await expect(page.getByRole('heading', { name: 'december.csv' })).toBeVisible()
  await expect(page.getByLabel('Bring the rows into')).toHaveValue('tbl_sales')
  await expect(page.getByLabel('Field for Qty')).toHaveValue('fld_sale_quantity')

  // The new customer's name doesn't match: add them.
  await page.getByRole('button', { name: 'Add it as new' }).click()
  const run = page.getByRole('button', { name: /Import 3 records/ })
  await expect(run).toBeEnabled()
  await run.click()

  await expect(page.getByText('2 records added to Sales')).toBeVisible()
  await page.getByRole('link', { name: 'Imports' }).first().click()
  await expect(page.getByText('2 added to Sales · 1 new linked records').first()).toBeVisible()
})

test('build a custom report from the Reports page', async ({ page }) => {
  await signIn(page)
  await page.goto(`${WS}/reports`)
  await page.getByRole('link', { name: 'New report' }).click()
  const title = unique('Sales count')
  await page.getByLabel('Title').fill(title)
  await page.getByRole('button', { name: 'Preview' }).click()
  await expect(page.getByRole('region', { name: 'Preview' })).toBeVisible()
  await page.getByRole('button', { name: 'Save report' }).click()
  await expect(page.getByRole('heading', { name: title })).toBeVisible()
})
