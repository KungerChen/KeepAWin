import {test,expect} from '@playwright/test'
import {readFileSync,mkdirSync,writeFileSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
const ui=JSON.parse(readFileSync(new URL('../../web/copy.json',import.meta.url),'utf8'))
const dir=fileURLToPath(new URL('../../.local/qa-screens/',import.meta.url))
mkdirSync(dir,{recursive:true})
test('new isolated live archive → worker → independent review → summary and source',async({page,request})=>{
  const events=[]
  page.on('pageerror',e=>events.push(e.message))
  page.on('request',r=>{
    if(!r.url().startsWith('http://127.0.0.1:18940/')&&!/^(data|blob):/.test(r.url())) events.push('external request')
  })
  page.on('response',r=>{if(r.status()>=400)events.push(r.status()+' '+r.url())})
  const session=await (await request.get('/api/session')).json()
  expect(session.demo).toBe(false)
  const api=async(action,data={})=>{
    const response=await request.post('/api/'+action,{headers:{'X-KeepAWin':session.token},data})
    expect(response.ok(),action+' '+response.status()).toBe(true)
    return response.json()
  }
  const result={start:new Date().toISOString(),routes:(await api('models')).routes}
  const original='今天下班后在公园跑步五公里，已经完成锻炼。'
  try{
    await page.goto('/#/today')
    expect(await api('entries')).toHaveLength(0)
    const text=page.locator('main textarea').first()
    await expect(text).toBeEditable()
    await text.fill(original)
    const ts=Date.now()
    await page.getByRole('button',{name:ui.saveBest,exact:true}).click()
    await expect(page.locator('.card.best .card-text')).toHaveText(original)
    result.saveVisibleMs=Date.now()-ts
    await expect.poll(async()=> (await api('entries'))[0]?.job,{timeout:60000,intervals:[1500]}).toBe('done')
    const [entry]=await api('entries')
    expect(entry.text).toBe(original)
    expect(original).toContain(entry.analysis.evidence)
    result.classification={key:(await api('analysis_history',{entry_id:entry.id}))[0].config_id,category:entry.analysis.category,status:entry.analysis.status}
    await expect(page.locator('.card.best .card-title')).toHaveText(entry.analysis.title,{timeout:12000})
    await expect(page.locator('.card.best .meta')).toContainText(entry.analysis.category)
    await page.screenshot({path:dir+'live-entry.png',animations:'disabled'})
    await page.goto('/#/review')
    await page.getByRole('button',{name:ui.reviewNow,exact:true}).click()
    await expect.poll(async()=>(await api('reviews')).find(x=>x.trigger==='manual')?.counts?.reviewed||0,{timeout:80000,intervals:[1500]}).toBe(1)
    const differences=await api('differences')
    result.disputes=differences.length
    if(differences.length) await expect(page.locator('.d-item').first()).toBeAttached({timeout:12000})
    await page.reload()
    await expect(page.locator('.task').first()).toBeAttached()
    await page.screenshot({path:dir+'live-review.png',animations:'disabled'})
    await page.goto('/#/weekly')
    await page.locator('.gen button[type=submit]').click()
    await expect(page.locator('.fact')).toHaveCount(1)
    const [report]=await api('reports')
    await expect.poll(async()=>(await api('report',{report_id:report.id})).summary_state,{timeout:50000,intervals:[1500]}).toBe('done')
    const out=await api('report',{report_id:report.id})
    expect(out.view.period.stats.items).toBe(1)
    expect(out.quotes[0].id).toBe(entry.id)
    expect(original).toContain(out.quotes[0].quote)
    await expect(page.locator('.quote-link').first()).toBeVisible({timeout:8000})
    await page.locator('.quote-link').first().click()
    await expect(page.getByRole('dialog')).toContainText(original)
    expect(await api('receipts')).toEqual([])
    expect((await api('health')).ok).toBe(true)
    result.citations=out.quotes.length
    result.errors=events
    result.end=new Date().toISOString()
    expect(events).toEqual([])
    writeFileSync(dir+'live-workflow.json',JSON.stringify(result,null,2))
  } finally {
    await api('model_route',{enabled:false,routes:result.routes})
  }
})
