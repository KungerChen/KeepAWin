import { test, expect } from '@playwright/test'
import { readFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'

const copy = file => JSON.parse(readFileSync(new URL(file, import.meta.url), 'utf8'))
const ui = copy('../../web/copy.json')
const mobile = copy('../../web/mobile/copy.json')
const desktop = 'http://127.0.0.1:19121'
const phone = 'http://127.0.0.1:19122'
const button = (root, name) => root.getByRole('button', { name, exact: true })
const writer = page => page.locator('#entry-text')
const iso = date => date.toISOString().slice(0, 10)
const shift = (day, count) => iso(new Date(Date.parse(day) + count * 86400000))

let call, today
test.beforeEach(async ({ context, request, baseURL }) => {
  expect(baseURL).toBe(desktop)
  await context.route('**/*', route =>
    [desktop, phone].includes(new URL(route.request().url()).origin) ? route.continue() : route.abort())
  const s = await (await request.get(desktop + '/api/session')).json()
  expect(s.demo).toBe(true)
  today = s.today
  call = async (action, data = {}) => {
    const r = await request.post(desktop + '/api/' + action, { headers: { 'X-KeepAWin': s.token }, data })
    expect(r.status(), action).toBe(200)
    return r.json()
  }
  await call('clear_draft')
})

async function openToday(page) {
  await page.goto('/#/today')
  await expect(writer(page)).toBeEditable()
}

async function calendar(page) {
  await page.locator('a.nav-item[href="#/archive"]').click()
  await button(page, ui.calendar).click()
  await expect(page.locator('.cal-grid')).toBeVisible()
}

for (const fast of [false, true]) {
  test(fast ? 'save before debounce checks another tab’s draft' : 'keyboard cannot bypass an unresolved draft conflict', async ({ page, context }) => {
    const other = await context.newPage()
    await openToday(page)
    await openToday(other)
    const theirs = 'draft-A-' + randomUUID()
    const mine = 'draft-B-' + randomUUID()
    await writer(other).fill(theirs)
    await expect.poll(async () => (await call('draft'))?.text).toBe(theirs)
    const started = Date.now()
    await writer(page).fill(mine)
    if (fast) {
      await button(page, ui.save).click()
      expect(Date.now() - started).toBeLessThan(900)
    } else {
      await expect(button(page, ui.useDraft)).toBeVisible()
      await writer(page).press('Control+Enter')
    }
    // Observe past the original debounce interval, including delayed draft cleanup.
    await page.waitForTimeout(1100)
    expect.soft((await call('draft'))?.text).toBe(theirs)
    expect.soft((await call('entries', { q: mine })).length).toBe(0)
    await expect(writer(page)).toHaveValue(mine)
    await button(page, ui.useDraft).click()
    await expect(writer(page)).toHaveValue(theirs)
    await expect.poll(async () => (await call('draft'))?.text).toBe(theirs)
  })
}

test('editing retains the revision seen before the background poll', async ({ page, context }) => {
  const initial = 'edit-' + randomUUID()
  await call('create', { text: initial, day: today })
  const other = await context.newPage()
  for (const tab of [page, other]) {
    await openToday(tab)
    await button(tab.locator('.card').filter({ hasText: initial }), ui.edit).click()
    await tab.locator('#d-edit-text').fill(initial + (tab === page ? '-A' : '-B'))
  }
  await button(other, ui.saveChanges).click()
  const current = async () => (await call('entries', { q: initial }))[0]?.text
  await expect.poll(current).toBe(initial + '-B')
  // The old detail view polls every 4 seconds for records awaiting analysis.
  await page.waitForTimeout(4700)
  const save = button(page, ui.saveChanges)
  if (await save.isEnabled()) await save.click()
  await page.waitForTimeout(450)
  expect(await current()).toBe(initial + '-B')
  await expect(page.locator('#d-edit-text')).toHaveValue(initial + '-A')
})

test('calendar search shows the matching record in a different month', async ({ page }) => {
  const day = shift(today.slice(0, 8) + '01', -1)
  const text = 'find-' + randomUUID()
  await call('create', { day, text })
  await openToday(page)
  await calendar(page)
  await page.getByRole('searchbox').fill(text)
  await expect(page.locator('.cal-day .tl-text')).toHaveText([text])
  await expect(page.locator('.cal-cell[aria-pressed="true"]')).toHaveAttribute('data-day', day)
})

test('month navigation synchronizes selection and clamps PageUp to month end', async ({ page }) => {
  await openToday(page)
  await calendar(page)
  const selected = page.locator('.cal-cell[aria-pressed="true"]:not(.out)')
  let first = today.slice(0, 8) + '01'
  do {
    first = shift(first, -1).slice(0, 8) + '01'
    await button(page, ui.prevMonth).click()
    await expect(page.locator('[data-day="' + first + '"]:not(.out)')).toBeVisible()
    await expect.soft(selected).toHaveCount(1, { timeout: 500 })
  } while (!['03', '05', '07', '10', '12'].includes(first.slice(5, 7)))
  const end = page.locator('[data-day="' + first.slice(0, 8) + '31"]')
  await end.click()
  await end.press('PageUp')
  await expect(selected).toHaveAttribute('data-day', shift(first, -1))
  await expect(selected).toBeFocused()
})

test('calendar backfill preserves the ordinary today draft', async ({ page }) => {
  const draft = 'ordinary-' + randomUUID()
  const note = 'backfill-' + randomUUID()
  await openToday(page)
  await writer(page).fill(draft)
  await expect.poll(async () => (await call('draft'))?.text).toBe(draft)
  await calendar(page)
  const prev = button(page, ui.prevMonth)
  const available = page.locator('.cal-cell:not(.has):not(.future):not(.out):not(.today)')
  if (!await available.count()) await prev.click()
  const day = await available.first().getAttribute('data-day')
  await available.first().click()
  await button(page, ui.backfillThisDay).click()
  await expect(writer(page)).toBeEditable()
  await expect(page.locator('.day-input')).toHaveValue(day)
  await expect(writer(page)).toHaveValue('')
  await writer(page).fill(note)
  await page.waitForTimeout(1150)
  await button(page, ui.save).click()
  await expect.poll(async () => (await call('entries', { q: note }))[0]?.day).toBe(day)
  await page.locator('a.nav-item[href="#/today"]').click()
  await expect(page.locator('.day-input')).toHaveValue(today)
  await expect(writer(page)).toHaveValue(draft)
  await page.reload()
  await expect(writer(page)).toHaveValue(draft)
})

test('mobile restores the date and saves yesterday’s draft to yesterday', async ({ page }) => {
  const pair = await call('mobile_pair', { write: true })
  expect(pair.origin).toBe(phone)
  await page.goto(phone)
  await page.locator('#pair-code').fill(pair.code)
  await page.locator('#pair-name').fill('isolated-usability')
  await button(page, mobile.mpPairSubmit).click()
  const note = 'yesterday-' + randomUUID()
  await button(page, mobile.mpDayYesterday).click()
  await page.locator('#compose').fill(note)
  await page.waitForTimeout(1100)
  await page.reload()
  await expect(page.locator('#compose')).toHaveValue(note)
  await page.locator('#view-note .save').click()
  await expect.poll(async () => (await call('entries', { q: note }))[0]?.day).toBe(shift(today, -1))
})

for (const navigation of ['link','history']) {
  test('rapid '+navigation+' navigation waits for a conflicting draft', async ({page})=>{
    await page.goto('/#/archive')
    await page.locator('.nav-item[href="#/today"]:visible').first().click()
    await expect(writer(page)).toBeEditable()
    const remote='saved-elsewhere-'+randomUUID()
    const mine='still-writing-'+randomUUID()
    await call('save_draft',{text:remote,day:today,expected:null})
    await writer(page).fill(mine)
    if(navigation==='link')await page.locator('.nav-item[href="#/archive"]:visible').first().click()
    else await page.goBack()
    await expect(button(page,ui.useDraft)).toBeVisible({timeout:3500})
    await expect(page).toHaveURL(/#\/today$/)
    await expect(writer(page)).toHaveValue(mine)
    expect((await call('draft')).text).toBe(remote)
    await button(page,ui.keepCurrent).click()
    await expect.poll(async()=>(await call('draft'))?.text).toBe(mine)
    await page.locator('.nav-item[href="#/archive"]:visible').first().click()
    await expect(page).toHaveURL(/#\/archive$/)
  })
}

test('typing and immediately switching pages saves the latest text',async({page})=>{
  await openToday(page)
  const text='immediate-'+randomUUID()
  await writer(page).fill(text)
  await page.locator('.nav-item[href="#/archive"]:visible').first().click()
  await expect(page).toHaveURL(/#\/archive$/)
  await page.locator('.nav-item[href="#/today"]:visible').first().click()
  await expect(writer(page)).toHaveValue(text)
  await expect(page.locator('dialog[open]')).toHaveCount(0)
})


test('separate widget windows preserve the first draft when one saves', async({page,context})=>{
  const old='widget-first-'+randomUUID()
  const fresh='widget-second-'+randomUUID()
  const other=await context.newPage()
  for(const tab of [page,other]){
    await tab.goto(desktop+'/widget.html')
    await expect(tab.locator('#w-text')).toBeEditable()
  }
  await other.locator('#w-text').fill(old)
  await expect.poll(async()=>(await call('draft',{key:'widget'}))?.text).toBe(old)
  await page.locator('#w-text').fill(fresh)
  await page.locator('#w-submit').click()
  await expect(page.locator('#w-again')).toBeVisible({timeout:3000})
  await expect(page.locator('#w-text')).toHaveValue(fresh)
  expect((await call('draft',{key:'widget'})).text).toBe(old)
  expect(await call('entries',{q:fresh})).toHaveLength(0)
  await page.locator('#w-again').click()
  await expect.poll(async()=>(await call('entries',{q:fresh})).length).toBe(1)
  await expect(page.locator('#w-text')).toHaveValue('')
  expect((await call('draft',{key:'widget'})).text).toBe(old)
})
