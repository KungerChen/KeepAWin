import { test, expect } from '@playwright/test'
import {readFileSync,mkdirSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
const read=path=>JSON.parse(readFileSync(new URL(path,import.meta.url),'utf8'))
const ui=read('../../web/copy.json')
const mobile=read('../../web/mobile/copy.json')
const desktop='http://127.0.0.1:18950'
const phone='http://127.0.0.1:18951'
const dir=fileURLToPath(new URL('../../.local/new-screens/',import.meta.url))
mkdirSync(dir,{recursive:true})
const b=(p,key)=>p.getByRole('button',{name:ui[key],exact:true})
const api=async request=>{
  const s=await (await request.get(desktop+'/api/session')).json()
  expect(s.demo).toBe(true)
  return async(action,params={})=>{
    const r=await request.post(desktop+'/api/'+action,{headers:{'X-KeepAWin':s.token},data:params})
    expect(r.status(),action).toBe(200)
    return r.json()
  }
}
let issues
test.beforeEach(async ({page})=>{
  issues=[]
  page.on('pageerror',x=>issues.push(x.message))
  page.on('request',r=>{
    if(![phone,desktop].includes(new URL(r.url()).origin)&&!r.url().startsWith('data:')) issues.push(r.url().split('?')[0])
  })
  page.on('response',r=>{
    if(r.status()>=400&&![phone+'/api/session',phone+'/api/entries'].includes(r.url()))issues.push(r.url()+' '+r.status())
  })
})
test.afterEach(async({page},info)=>{
  if(info.status!=='passed'&&!page.isClosed()) {
    await page.screenshot({path:dir+'failure-'+info.title.slice(0,6)+'.png'}).catch(()=>{})
    console.log('error panel',await page.locator('[role=alert]').allInnerTexts(),issues)
  }
  expect(issues).toEqual([])
})
async function shot(page,name,fullPage=false){
  await page.evaluate(async()=>{
    await document.fonts.ready
    await Promise.all(document.getAnimations().filter(a=>a.playState==='running'&&a.effect?.getComputedTiming().endTime<3500)
      .map(a=>a.finished.catch(()=>{})))
  })
  await page.screenshot({path:dir+name+'.png',animations:'disabled',fullPage})
  const missing=await page.evaluate(()=>document.body.innerText.split('\n').map(x=>x.trim()).filter(x=>/^(?:pr|gr|ac|pe|mp)[A-Z][a-zA-Z_]+$|^\{\w+\}$/.test(x)))
  expect(missing).toEqual([])
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true)
}
test('ring, tree, forest, activity, replay and reduced motion',async({page,request})=>{
  const call=await api(request)
  const totals=await call('growth',{year:2026,as_of:'2026-12-31'})
  expect(totals.facts).toHaveLength(48)
  expect(totals.projects.length).toBe(3)
  await page.goto('/#/growth')
  await expect(page.locator('.ring').first()).toBeVisible()
  await shot(page,'rings')
  await shot(page,'rings-full',true)
  const main=page.locator('.gr-tabs').first()
  for(const part of ['tree','forest','ring']){
    await main.getByRole('tab',{name:ui['grView_'+part]}).click()
    await expect(main.getByRole('tab',{name:ui['grView_'+part]})).toHaveAttribute('aria-selected','true')
    await shot(page,part)
  }
  const charts=page.locator('.gr-tabs').last()
  for(const part of ['category','calendar','month']){
    await charts.getByRole('tab',{name:ui['grView_'+part]}).click()
    await expect(charts.getByRole('tab',{name:ui['grView_'+part]})).toHaveAttribute('aria-selected','true')
  }
  await b(page,'grReplayOpen').click()
  const dialog=page.locator('dialog.rp')
  await expect(dialog).toBeVisible()
  await dialog.locator('.rp-play').click()
  await shot(page,'replay')
  await dialog.locator('.rp-play').click()
  await dialog.locator('.rp-play').click()
  await b(dialog,'grRpNext').click()
  await shot(page,'replay-day')
  await b(dialog,'grRpStatic').click()
  await expect(b(dialog,'grRpStatic')).toHaveAttribute('aria-pressed','true')
  await page.keyboard.press('Escape')
  await expect(dialog).not.toBeVisible()
  await page.emulateMedia({reducedMotion:'reduce'})
  await page.goto('/#/settings')
  await page.locator('#reduce-motion').check()
  await page.reload()
  await expect(page.locator('#reduce-motion')).toBeChecked()
  await page.goto('/#/growth')
  await b(page,'grReplayOpen').click()
  await expect(b(dialog,'grRpStatic')).toHaveAttribute('aria-pressed','true')
  await page.setViewportSize({width:390,height:844})
  await shot(page,'phone-replay')
  await page.keyboard.press('Escape')
  await shot(page,'phone-rings')
})
test('period records, export and immutable evidence',async({page,request})=>{
  const call=await api(request)
  const year=(await call('periods',{period:'year'})).find(x=>x.as_of==='2026-12-13')
  expect(year).toBeTruthy()
  await page.goto('/#/periods?id='+year.id)
  await expect(page.locator('.pe-report')).toBeVisible()
  await expect(page.locator('.keep-text').first()).toBeVisible()
  await expect(page.locator('.pe-picker input[type=date]').last()).toHaveValue(year.as_of)
  await expect(page.locator('.rp-diff')).toHaveCount(0)
  await shot(page,'period')
  const raw=await page.locator('.keep-text').first().innerText()
  await page.locator('.keep-text').first().click()
  await expect(page.getByRole('dialog')).toContainText(raw.slice(0,12))
  await page.keyboard.press('Escape')
  const exportSection=page.locator('.pe-report .exp')
  const kind=exportSection.locator('.exp-btn').filter({hasText:'MD'})
  await kind.click()
  const data=page.waitForEvent('download',{timeout:12000})
  await page.locator('dialog[open] .btn-primary, dialog[open] .btn-danger-solid').last().click()
  const md=readFileSync(await (await data).path(),'utf8')
  expect(md).toContain('2026')
  await b(page,'peReplay').click()
  await expect(page).toHaveURL(/#\/growth\?id=/)
  await expect(b(page,'grSwitchLive')).toBeVisible()
  await page.setViewportSize({width:375,height:812})
  await page.goto('/#/periods?id='+year.id)
  await expect(page.locator('.pe-report')).toBeVisible()
  await expect(page.locator('.toasts .toast')).toHaveCount(0)
  await shot(page,'phone-period')
})
test('project timeline and preview before a rule change',async({page,request})=>{
  const call=await api(request)
  await page.goto('/#/projects')
  await expect(page.locator('.pl-item')).toHaveCount(3)
  await page.locator('.pl-item').last().click()
  await shot(page,'projects')
  await b(page,'prTabRules').click()
  await page.locator('.r-pair input').first().fill('跑完')
  await page.locator('.r-pair select').selectOption({label:'健康运动'})
  await b(page,'prPreviewAction').click()
  await expect(page.locator('.pv-row').first()).toBeVisible()
  await shot(page,'rule-preview')
  expect((await call('projects')).rules).toHaveLength(0)
  await b(page,'prRuleConfirmAction').first().click()
  await page.locator('dialog[open] .btn-primary,dialog[open] .btn-danger-solid').last().click()
  await expect.poll(async()=>(await call('projects')).rules.length).toBe(1)
  await page.setViewportSize({width:375,height:812})
  await shot(page,'phone-rules')
})
test('widget and notification options are independent of the main screen',async({page,request})=>{
  const call=await api(request)
  await page.goto('/#/settings')
  const access=page.locator('#set-access')
  await access.locator('.ac-toggle').filter({hasText:ui.acSecWidget}).click()
  const popup=page.waitForEvent('popup')
  await b(access,'acWidgetOpen').click()
  const w=await popup
  await w.setViewportSize({width:360,height:480})
  await w.emulateMedia({reducedMotion:'reduce'})
  await expect(w.locator('textarea')).toBeEditable()
  const text='用独立小窗写下一件小事'
  await w.locator('textarea').fill(text)
  await shot(w,'widget')
  await w.locator('#w-submit').click()
  await expect.poll(async()=>(await call('entries',{q:text})).length).toBe(1)
  await expect(w.locator('#w-ribbon.drop')).toBeAttached()
  expect(await w.locator('#w-ribbon').evaluate(n=>parseFloat(getComputedStyle(n).animationDuration))).toBeGreaterThan(0.1)
  await page.locator('#reduce-motion').check()
  await expect(w.locator('html')).toHaveClass(/motion-reduced/)
  await page.locator('#reduce-motion').uncheck()
  await expect(w.locator('html')).not.toHaveClass(/motion-reduced/)
  await w.close()
  expect((await call('settings')).email).toBeFalsy()
  expect(Object.values(await call('channels')).every(x=>!x.authorized)).toBe(true)
})


async function connectPhone(page,request,write){
  const call=await api(request)
  const state=await call('mobile_status')
  expect(state.enabled).toBe(true)
  const pair=await call('mobile_pair',{write})
  expect(pair.origin).toBe(phone)
  await page.setViewportSize({width:390,height:844})
  await page.goto(phone)
  await page.locator('#pair-code').fill(pair.code)
  await page.locator('#pair-name').fill('isolated-qa')
  await page.getByRole('button',{name:mobile.mpPairSubmit,exact:true}).click()
  await expect(page.locator('#compose')).toBeVisible()
  await page.evaluate(async()=>{await navigator.serviceWorker.ready})
  return call
}
test('mobile replay and revocation after an offline batch of ten',async({page,context,request})=>{
  test.setTimeout(90000)
  await page.emulateMedia({reducedMotion:'reduce'})
  const call=await connectPhone(page,request,true)
  const devices=(await call('mobile_status')).devices
  const mine=devices.find(d=>d.name==='isolated-qa'&&!d.revoked)
  expect(mine.write).toBe(true)
  expect(await page.locator('.nh-sprig path').first().evaluate(n=>parseFloat(getComputedStyle(n).animationDuration))).toBeGreaterThan(0.3)
  await shot(page,'mobile')
  await page.locator('#tab-weekly').click()
  await expect(page.locator('#yr-entry')).toBeEnabled()
  await page.locator('#yr-entry').click()
  await page.locator('[data-yid]').first().click()
  await expect(page.locator('.yr-big')).toBeVisible()
  await expect(page.locator('#view-weekly .rp-head .rp-meta')).toContainText('12/13')
  await expect(page.locator('.yr-main').first()).toHaveText(mobile.mpPause)
  await expect(page.locator('.yr-slide').first()).toBeVisible({timeout:11000})
  await page.locator('.yr-main').first().click()
  await expect(page.locator('.yr-main').first()).toHaveText(mobile.mpPlay)
  await shot(page,'mobile-replay')
  await page.locator('#tab-note').click()
  await expect(page.locator('#compose')).toBeEditable()
  await context.setOffline(true)
  const phrase='未传试写-'
  for(let i=1;i<=10;i++){
    await page.locator('#compose').fill(phrase+String(i).padStart(2,'0'))
    await page.locator('#view-note .save').click()
    await expect(page.locator('#compose')).toHaveValue('')
    expect(await page.locator('.toast').count()).toBeLessThanOrEqual(1)
    const free=await page.locator('#view-note .save').evaluate(el=>{
      const r=el.getBoundingClientRect()
      return el.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2))
    })
    expect(free).toBe(true)
  }
  expect((await call('entries',{q:phrase})).length).toBe(0)
  const state=await page.evaluate(async needle=>{
    const db=await new Promise((ok,no)=>{const q=indexedDB.open('keepawin-phone');q.onsuccess=()=>ok(q.result);q.onerror=no})
    const rows=await new Promise((ok,no)=>{const q=db.transaction('queue').objectStore('queue').getAll();q.onsuccess=()=>ok(q.result);q.onerror=no})
    const keys=await caches.keys()
    const paths=(await Promise.all(keys.map(async key=>(await (await caches.open(key)).keys()).map(req=>new URL(req.url).pathname)))).flat()
    db.close()
    return {size:rows.length,sealed:rows.every(r=>r.iv&&r.ct&&!r.text),plain:JSON.stringify(rows).includes(needle)||JSON.stringify(localStorage).includes(needle),api:paths.some(p=>p.startsWith('/api/'))}
  },phrase)
  expect(state).toEqual({size:10,sealed:true,plain:false,api:false})
  await expect(page.locator('#view-note')).toContainText(phrase+'10')
  await shot(page,'mobile-offline')
  const orig=page
  await orig.close()
  const resumed=await context.newPage()
  await resumed.setViewportSize({width:390,height:844})
  resumed.on('pageerror',e=>issues.push(e.message))
  await resumed.goto(phone)
  await expect(resumed.locator('body')).toContainText(phrase+'01')
  await expect(resumed.locator('body')).toContainText(phrase+'10')
  await context.setOffline(false)
  await resumed.bringToFront()
  await expect.poll(async()=> (await call('entries',{q:phrase})).length,{timeout:18000,intervals:[600]}).toBe(10)
  await resumed.reload()
  await resumed.locator('#tab-recent').click()
  await expect(resumed.locator('body')).toContainText(phrase+'10')
  expect((await call('entries',{q:phrase})).length).toBe(10)
  await call('mobile_revoke',{device_id:mine.device_id})
  await resumed.reload()
  await expect(resumed.locator('#pair-code')).toBeVisible()
})
test('read only phone cannot write, phone API cannot read settings',async({page,request})=>{
  const call=await connectPhone(page,request,false)
  await expect(page.locator('#compose')).toBeDisabled()
  await expect(page.getByText(mobile.mpReadOnly,{exact:true})).toBeVisible()
  const result=await page.evaluate(async()=>{
    const client=async(action,token='')=>fetch('/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-KeepAWin':token},body:'{}'})
    const sessionResponse=await fetch('/api/session',{method:'POST',headers:{'Content-Type':'application/json'},credentials:'same-origin',body:'{}'})
    if (!sessionResponse.ok) throw Error('Session HTTP '+sessionResponse.status)
    const user=await sessionResponse.json()
    if(!user.token || user.write) throw Error('Expected read-only authenticated session')
    return [(await client('sync',user.token)).status,(await client('settings',user.token)).status,(await client('models',user.token)).status]
  })
  expect(result).toEqual([403,404,404])
  expect(issues).toEqual([phone+'/api/sync 403',phone+'/api/settings 404',phone+'/api/models 404'])
  issues=[]
  expect((await call('mobile_status')).devices.some(d=>!d.write)).toBe(true)
})


test('offline storage full keeps the original and never announces success',async({page,context,request})=>{
  const call=await connectPhone(page,request,true)
  await context.setOffline(true)
  await page.evaluate(()=>{
    const put=IDBObjectStore.prototype.put
    IDBObjectStore.prototype.put=function(...args){
      if(this.name==='queue')throw new DOMException('test case','QuotaExceededError')
      return put.apply(this,args)
    }
  })
  const text='写满回归，保留手里这句话。'
  await page.locator('#compose').fill(text)
  await page.locator('#view-note .save').click()
  await expect(page.locator('.save-fail')).toContainText(mobile.mpSaveFailed)
  await expect(page.locator('#compose')).toHaveValue(text)
  await expect(page.locator('.q-card')).toHaveCount(0)
  expect(await call('entries',{q:text})).toHaveLength(0)
})
test('local calendar reminder is private and missing on-device speech never triggers a cloud call',async({page,request})=>{
  await page.addInitScript(()=>{
    for(const k of ['SpeechRecognition','webkitSpeechRecognition'])Object.defineProperty(window,k,{value:undefined})
  })
  await connectPhone(page,request,true)
  await expect(page.locator('.mic')).toBeHidden()
  await page.locator('#tab-me').click()
  await expect(page.locator('body')).toContainText(mobile.mpVoiceUnsupported)
  await page.getByRole('button',{name:mobile.mpSunday,exact:true}).click()
  await page.locator('.input-time').fill('19:25')
  const download=page.waitForEvent('download')
  await page.getByRole('button',{name:mobile.mpReminderDownload,exact:true}).click()
  const file=await download
  expect(file.suggestedFilename()).toBe('keepawin-weekend.ics')
  const data=readFileSync(await file.path(),'utf8').replace(/\r\n /g,'')
  expect(data).toContain('RRULE:FREQ=WEEKLY;BYDAY=SU')
  expect(data).toMatch(/DTSTART:\d{8}T192500/)
  expect(data).toContain('SUMMARY:'+mobile.mpIcsSummary)
  expect(data).toContain('DESCRIPTION:'+mobile.mpIcsDescription)
  expect(data).not.toMatch(/https?:|token|isolated-qa|Tailscale/i)
})
test.describe('touch phone',()=>{
  test.use({isMobile:true,hasTouch:true})
  test('quick entry stays tappable while the offline queue grows',async({page,context,request})=>{
    const call=await connectPhone(page,request,true)
    await context.setOffline(true)
    for(const [width,height] of [[360,740],[390,844],[430,932]]){
      await page.setViewportSize({width,height})
      const input=page.locator('#compose')
      const submit=page.locator('#view-note .save')
      for(let i=1;i<=5;i++){
        await input.tap()
        await input.fill('仅触屏测试-'+width+'-'+i)
        await submit.tap()
        await expect(input).toHaveValue('')
        expect(await page.locator('.toast').count()).toBeLessThanOrEqual(1)
      }
    }
    await expect(page.locator('.q-card')).toHaveCount(15)
    expect(await call('entries',{q:'仅触屏测试-'})).toHaveLength(0)
  })
})


test('month, category, heatmap and day drawer agree with the published snapshot',async({page,request})=>{
  const call=await api(request)
  const frozen=(await call('periods',{period:'year'})).find(r=>r.as_of==='2026-12-13')
  const {facts}=await call('growth',{report_id:frozen.id})
  await page.emulateMedia({reducedMotion:'reduce'})
  await page.goto('/#/settings')
  await page.locator('#reduce-motion').check()
  await page.goto('/#/growth?id='+frozen.id)
  await expect(b(page,'grSwitchLive')).toBeVisible()
  const charts=page.locator('.gr-tabs').last()
  const select=key=>charts.getByRole('tab',{name:ui['grView_'+key]}).click()
  const count=rows=>[rows.length,new Set(rows.map(f=>f.day)).size]
  const month=Array.from({length:12},(_,n)=>count(facts.filter(f=>+f.day.slice(5,7)===n+1)))
  for(const [index,title] of ['grMetricItems','grMetricDays'].entries()){
    await b(page,title).click()
    await select('month')
    const expected=month.map(row=>row[index])
    await expect(page.locator('.mt .val')).toHaveText(expected.map(String))
    await select('calendar')
    await expect(page.locator('.hm-cell')).toHaveCount(365)
    await expect(page.locator('.hm-total')).toHaveText(expected.map(String))
    await select('category')
    await expect(page.locator('.cs-row')).toHaveCount(new Set(facts.map(f=>f.fields.category)).size)
    for(const row of await page.locator('.cs-row').all()){
      const name=await row.locator('.cs-name').innerText()
      const value=count(facts.filter(f=>f.fields.category===name))[index]
      await expect(row.locator('.cs-v')).toHaveText(String(value))
    }
  }
  await page.locator('input[type=range]').fill('68')
  const both=facts.filter(f=>f.day==='2026-03-09')
  expect(both).toHaveLength(2)
  await page.locator('.dp-open').click()
  for(const f of both)await expect(page.locator('dialog[open]')).toContainText(f.text)
  await page.keyboard.press('Escape')
  await expect(page.locator('dialog[open]')).toHaveCount(0)
  await b(page,'grReplayOpen').click()
  const dialog=page.locator('dialog.rp')
  await expect(dialog.locator('.sc')).toHaveCount(5)
  const excerpt=await dialog.locator('.kd-text').first().innerText()
  await dialog.locator('.kd-ev').first().click()
  await expect(page.locator('dialog[open]:not(.rp)')).toContainText(excerpt.trim().slice(0,10))
  await page.keyboard.press('Escape')
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('.kd-text').first()).toHaveText(excerpt.trim())
})


async function simulatedRecognizer(page,mode){
  await page.addInitScript(mode=>{
    window.speechLog=[]
    class Speech {
      static async available(params){
        window.speechLog.push(['available',params.processLocally,params.langs[0]])
        return 'available'
      }
      get processLocally(){return this.local===true}
      set processLocally(v){this.local=v}
      start(){
        window.speechLog.push(['start',this.processLocally,this.lang])
        setTimeout(()=>{
          if (mode==='denied') this.onerror?.({error:'not-allowed'})
          else {
            const result=[{transcript:'阳台的薄荷长出了新叶。'}]
            result.isFinal=true
            this.onresult?.({resultIndex:0,results:[result]})
          }
          this.onend?.()
        },80)
      }
      stop(){this.onend?.()}
      abort(){this.onend?.()}
    }
    window.SpeechRecognition=Speech
    window.webkitSpeechRecognition=Speech
  },mode)
}
for(const device of ['desktop','phone']){
  for(const mode of ['preview','denied']){
    test(device+' simulated on-device voice '+mode,async({page,request})=>{
      const isPhone=device==='phone'
      const call=await api(request)
      const submitTexts=[]
      page.on('request',r=>{
        if(r.method()==='POST' && (r.postData()||'').includes('阳台的薄荷长出了新叶。'))submitTexts.push(r.url())
      })
      await simulatedRecognizer(page,mode)
      if(isPhone) await connectPhone(page,request,true)
      else{
        await page.setViewportSize({width:375,height:812})
        await page.goto('/#/today')
      }
      const edit=page.locator(isPhone?'#compose':'#entry-text')
      await expect(edit).toBeEditable()
      await edit.fill('手写部分。')
      await page.locator(isPhone?'.mic':'#voice-toggle').click()
      if(mode==='preview'){
        const add=page.getByRole('button',{name:mobile.mpVoiceInsert,exact:true})
        await expect(add).toBeVisible()
        await expect(page.locator('body')).toContainText('阳台的薄荷长出了新叶。')
        await expect(edit).toHaveValue('手写部分。')
        expect(submitTexts).toEqual([])
        expect(await call('entries',{q:'阳台的薄荷长出了新叶。'})).toHaveLength(0)
        if(!isPhone)await shot(page,'speech-preview')
        await add.click()
        await expect(edit).toHaveValue(/阳台的薄荷长出了新叶。/)
        expect(await edit.inputValue()).toContain('手写部分。')
      }else{
        await expect(page.locator('body')).toContainText(mobile.mpVoiceDenied)
        await expect(edit).toHaveValue('手写部分。')
        await edit.fill('仍然可以打字。')
        await expect(edit).toHaveValue('仍然可以打字。')
        expect(submitTexts).toEqual([])
      }
      const calls=await page.evaluate(()=>window.speechLog)
      expect(calls).toContainEqual(['available',true,'zh-CN'])
      expect(calls).toContainEqual(['start',true,'zh-CN'])
      expect(calls.every(([,local])=>local===true)).toBe(true)
    })
  }
}


test('phone opt-out persists and annual view can still be started manually',async({page,request})=>{
  await connectPhone(page,request,false)
  await page.locator('#tab-me').click()
  await page.locator('#reduce-motion').check()
  await page.reload()
  await expect(page.locator('html')).toHaveClass(/motion-reduced/)
  await page.locator('#tab-weekly').click()
  await page.locator('#yr-entry').click()
  await page.locator('[data-yid]').first().click()
  await expect(page.locator('.yr-list')).toBeVisible()
  await expect(page.locator('.yr-main').first()).toHaveText(mobile.mpReplay)
  await page.locator('.yr-main').first().click()
  await expect(page.locator('.yr-main').first()).toHaveText(mobile.mpPause)
  await page.locator('#tab-me').click()
  await page.locator('#reduce-motion').uncheck()
  await page.reload()
  await expect(page.locator('#compose')).toBeVisible()
  await expect(page.locator('html')).not.toHaveClass(/motion-reduced/)
})
