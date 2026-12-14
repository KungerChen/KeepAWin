import {test,expect} from '@playwright/test'
import {readFileSync} from 'node:fs'

const ui=JSON.parse(readFileSync(new URL('../../web/copy.json',import.meta.url),'utf8'))
const button=(page,key)=>page.getByRole('button',{name:ui[key],exact:true})
const reduced=page=>page.evaluate(()=>matchMedia('(prefers-reduced-motion: reduce)').matches)
const ms=locator=>locator.first().evaluate(el=>{
  const style=getComputedStyle(el)
  return style.animationName==='none'?0:1000*parseFloat(style.animationDuration)
})
const tour='http://127.0.0.1:18950'
const regular='http://127.0.0.1:18952'

async function checkDraw(path){
  await expect(path.first()).toBeVisible()
  expect(await ms(path)).toBeGreaterThan(300)
  const offsets=await path.first().evaluate(async el=>{
    const values=new Set()
    const t=performance.now()
    while(performance.now()-t<2300 && values.size<3){
      await new Promise(requestAnimationFrame)
      const offset=parseFloat(getComputedStyle(el).strokeDashoffset)
      if(offset>0&&offset<1)values.add(offset)
    }
    return values.size
  })
  expect(offsets).toBeGreaterThanOrEqual(3)
}
async function noPlayer(page){
  await expect(page.locator('video,#tour-preview,.demo-ops,.motion-toggle')).toHaveCount(0,{timeout:1000})
  await expect(page.locator('body')).not.toContainText('看 28 秒实录')
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true)
}
async function setReduce(page,value){
  await page.goto('/#/settings')
  const switcher=page.locator('#reduce-motion')
  await switcher.setChecked(value,{timeout:3000})
  await expect(switcher).toBeChecked({checked:value})
}
let problems
test.beforeEach(async({page})=>{
  problems=[]
  page.on('pageerror',e=>problems.push(e.message))
  page.on('request',r=>{
    if(r.resourceType()==='media'||![tour,regular].includes(new URL(r.url()).origin))problems.push(r.resourceType())
  })
  page.on('response',r=>{if(r.status()>=400)problems.push(r.status())})
  await page.emulateMedia({reducedMotion:'reduce'})
  expect(await reduced(page)).toBe(true)
})
test.afterEach(()=>expect(problems).toEqual([]))

for(const [kind,origin] of [['tour',tour],['regular',regular]]){
  test(kind+' fresh session, save, reload, tree, forest, replay and new session',async({page,request,browser})=>{
    const session=await (await request.get(origin+'/api/session')).json()
    expect(session.demo).toBe(kind==='tour')
    const call=async(action,data={})=>{
      const response=await request.post(origin+'/api/'+action,{headers:{'X-KeepAWin':session.token},data})
      expect(response.ok()).toBe(true)
      return response.json()
    }
    if(kind==='regular'){
      expect(await call('entries')).toHaveLength(0)
      await call('model_route',{routes:(await call('models')).routes,enabled:false})
    }
    await page.addInitScript(()=>{
      window.eventsSeen=[]
      document.addEventListener('animationstart',ev=>window.eventsSeen.push(ev.animationName))
    })
    await page.goto(origin)
    const edit=page.locator('#entry-text')
    await expect(edit).toBeEditable()
    await noPlayer(page)
    await checkDraw(page.locator('.corner-sprig path'))
    const text='把书架上最后一层也整理好了。'
    await edit.fill(text)
    await button(page,'saveBest').click()
    await expect(page.locator('.card.best .card-text')).toHaveText(text)
    expect(await ms(page.locator('.stamp'))).toBeGreaterThan(250)
    await expect.poll(()=>page.evaluate(()=>window.eventsSeen)).toEqual(expect.arrayContaining([
      expect.stringMatching(/^stamp(?:-|$)/),'ribbon-drop',expect.stringMatching(/^ink-stroke(?:-|$)/),
      expect.stringMatching(/^view-in(?:-|$)/)
    ]))
    await page.reload()
    await expect(edit).toBeEditable()
    await noPlayer(page)
    await checkDraw(page.locator('.corner-sprig path'))
    await page.locator('.nav-item[href="#/growth"]:visible').first().click()
    await checkDraw(page.locator('.ring .base'))
    await noPlayer(page)
    for(const [key,selector] of [['grView_tree','.tree-layout .ground'],['grView_forest','.forest-layout .ground']]){
      await page.getByRole('tab',{name:ui[key]}).click()
      await checkDraw(page.locator(selector))
    }
    await button(page,'grReplayOpen').click()
    const dlg=page.locator('dialog.rp')
    await expect(dlg.locator('.rp-play')).toHaveAttribute('aria-pressed','true')
    await expect(dlg.locator('.rp-fill')).toBeVisible()
    expect(await ms(dlg.locator('.rp-fill'))).toBeGreaterThan(1000)
    if(kind==='tour'){
      const num=dlg.locator('.num-main b')
      const start=Number(await num.innerText())
      await expect.poll(async()=>Number(await num.innerText())).toBeGreaterThan(start)
      await expect(dlg.locator('.sc-days')).toBeVisible({timeout:9300})
      for(const scene of ['projects','month','ring']){
        await button(dlg,'grRpNext').click()
        await expect(dlg.locator('.sc-'+scene)).toBeVisible()
      }
      await checkDraw(dlg.locator('.ring .base'))
    }
    await page.keyboard.press('Escape')
    const fresh=await browser.newContext({reducedMotion:'reduce'})
    try{
      const p=await fresh.newPage()
      await p.goto(origin+'/#/growth')
      expect(await reduced(p)).toBe(true)
      await checkDraw(p.locator('.ring .base'))
      await button(p,'grReplayOpen').click()
      await expect(p.locator('.rp-play')).toHaveAttribute('aria-pressed','true')
    }finally{await fresh.close()}
    expect((await request.get(origin+'/tour-28.mp4')).status()).toBe(404)
  })
}
test('motion stays enabled on narrow screens and after a browser preference change',async({page})=>{
  await page.setViewportSize({width:375,height:812})
  await page.emulateMedia({reducedMotion:'no-preference'})
  await page.goto('/#/today')
  await expect(page.locator('#entry-text')).toBeEditable()
  await noPlayer(page)
  await page.emulateMedia({reducedMotion:'reduce'})
  await page.goto('/#/growth')
  await checkDraw(page.locator('.ring .base'))
  await noPlayer(page)
  await button(page,'grReplayOpen').click()
  await expect(page.locator('dialog.rp .rp-play')).toHaveAttribute('aria-pressed','true')
  await page.emulateMedia({reducedMotion:'no-preference'})
  await page.emulateMedia({reducedMotion:'reduce'})
  await expect(page.locator('dialog.rp .rp-play')).toHaveAttribute('aria-pressed','true')
})
test('only explicit app preference reduces motion, manual play is local to one replay',async({page})=>{
  await page.goto('/#/settings')
  await expect(page.locator('#reduce-motion')).not.toBeChecked()
  await setReduce(page,true)
  await page.emulateMedia({reducedMotion:'no-preference'})
  await page.reload()
  await expect(page.locator('#reduce-motion')).toBeChecked()
  await page.goto('/#/today')
  await expect(page.locator('#entry-text')).toBeEditable()
  await page.locator('#entry-text').fill('应用内主动减少动效。')
  await button(page,'save').click()
  await expect(page.locator('.stamp')).toBeAttached()
  expect(await ms(page.locator('.stamp'))).toBeLessThanOrEqual(1)
  await page.goto('/#/growth')
  await expect(page.locator('.ring')).toBeVisible()
  expect(await ms(page.locator('.ring .base'))).toBeLessThanOrEqual(1)
  await button(page,'grReplayOpen').click()
  const dlg=page.locator('dialog.rp')
  await expect(button(dlg,'grRpStatic')).toHaveAttribute('aria-pressed','true')
  await expect(dlg.locator('.sc')).toHaveCount(5)
  await button(dlg.locator('.rp-mode'),'grRpPlayMode').click()
  await expect(dlg.locator('.rp-play')).toHaveAttribute('aria-pressed','true')
  await button(dlg.locator('.rp-mode'),'grRpPlayMode').click()
  await expect(dlg.locator('.rp-play')).toHaveAttribute('aria-pressed','true')
  await dlg.locator('.rp-play').click()
  await expect(dlg.locator('.rp-play')).toHaveAttribute('aria-pressed','false')
  await dlg.locator('.rp-seg').last().click()
  await checkDraw(dlg.locator('.ring .base'))
  await button(dlg,'grRpStatic').click()
  await button(dlg.locator('.rp-ctl'),'grRpPlayMode').click()
  await expect(dlg.locator('.rp-play')).toHaveAttribute('aria-pressed','true')
  await page.keyboard.press('Escape')
  await button(page,'grReplayOpen').click()
  await expect(button(dlg,'grRpStatic')).toHaveAttribute('aria-pressed','true')
  await page.keyboard.press('Escape')
  await setReduce(page,false)
  await page.emulateMedia({reducedMotion:'reduce'})
  await page.goto('/#/growth')
  await checkDraw(page.locator('.ring .base'))
})
test('blocked preference storage never disables motion on startup',async({page})=>{
  await page.addInitScript(()=>{
    for(const key of ['localStorage','sessionStorage']){
      Object.defineProperty(window,key,{get(){throw new DOMException('blocked','SecurityError')}})
    }
  })
  await page.goto('/#/growth')
  await checkDraw(page.locator('.ring .base'))
  await page.reload()
  await checkDraw(page.locator('.ring .base'))
})
