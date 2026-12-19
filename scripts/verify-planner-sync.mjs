import { createRequire } from 'node:module'
import { mkdir, writeFile } from 'node:fs/promises'
const { chromium, expect } = createRequire(new URL('../frontend/package.json', import.meta.url))('@playwright/test')
const baseURL = 'http://127.0.0.1:' + (process.env.TIMEBOX_DEV_WEB_PORT ?? '15179')
const evidence = 'artifacts/sync369/web'
await mkdir(evidence, {recursive: true})
const browser = await chromium.launch()
const context = await browser.newContext({baseURL, viewport:{width:1440,height:900}})
let paused = false
let dropped = false
const name = 'Quartz ' + Date.now()
const page = await context.newPage()
page.on('pageerror', error => console.error(error.message))
page.setDefaultTimeout(7000)
const heading = (page, name) => page.getByRole('heading', {name, exact:true})
const rename = async (page, before, after) => {
  await heading(page, before).click()
  await page.getByRole('textbox', {name:'Title',exact:true}).fill(after)
  await page.getByRole('button',{name:'Save',exact:true}).click()
  await expect(heading(page,after)).toBeVisible()
}
try {
  await page.goto('/dev-sync.html')
  await page.getByText('Alice').click()
  await expect(heading(page, 'Draft weekly plan')).toBeVisible({timeout:15000})
  const second = await context.newPage()
  await second.goto('/battle-plan')
  await expect(heading(second, 'Draft weekly plan')).toBeVisible()
  const token = await page.evaluate(() => JSON.parse(localStorage.getItem('timebox-staging:' + location.origin + '/api')).access_token)
  const api = async () => (await context.request.get('/api/tasks?state=active',{headers:{Authorization:'Bearer '+token}})).json()
  await context.route('**/sync/battle-plan/**', async route => {
    if (paused) return route.fulfill({status:503})
    if (!dropped && route.request().url().endsWith('/commands')) {
      dropped = true
      await route.fetch()
      return route.fulfill({status:504})
    }
    return route.continue()
  })
  paused = true
  const open = page.getByRole('region',{name:'To Do tasks'})
  await open.getByRole('button',{name:'Add To Do task'}).click()
  await open.getByLabel('Task title').fill(name)
  await open.getByRole('button',{name:'Add task',exact:true}).click()
  await rename(page,name,name+' first')
  await expect(heading(second,name+' first')).toBeVisible()
  await rename(second,name+' first',name+' final')
  // Recreate the original single-record format with the real unsent chain.
  await second.close()
  await page.goto('/dev-sync.html')
  await page.evaluate(async () => {
    const [info] = (await indexedDB.databases()).filter(d => d.name.includes(':battle:'))
    const result = request => new Promise((resolve, reject) => {
      request.onsuccess = () => resolve(request.result)
      request.onerror = () => reject(request.error)
    })
    const db = await result(indexedDB.open(info.name))
    const store = db.transaction('planner').objectStore('planner')
    const [queue, snapshot] = await Promise.all([result(store.get('active')), result(store.get('snapshot'))])
    if (queue.edits.length !== 3) throw Error('Expected three unsent edits')
    db.close()
    await result(indexedDB.deleteDatabase(info.name))
    const open = indexedDB.open(info.name, 1)
    open.onupgradeneeded = () => open.result.createObjectStore('planner').put({...queue, snapshot}, 'active')
    const legacy = await result(open)
    legacy.close()
  })
  await page.goto('/battle-plan')
  await expect(heading(page,name+' final')).toBeVisible()
  const observer = await context.newPage()
  await observer.goto('/battle-plan')
  await expect(heading(observer,name+' final')).toBeVisible()
  expect((await api()).items.some(t=>t.title.startsWith(name))).toBe(false)
  await page.screenshot({path:evidence+'/paused.png'})
  await page.evaluate(() => {
    const put = IDBObjectStore.prototype.put
    IDBObjectStore.prototype.put = function (...args) {
      if (this.name === 'planner') {
        IDBObjectStore.prototype.put = put
        throw new DOMException('Synthetic quota failure', 'QuotaExceededError')
      }
      return put.apply(this, args)
    }
  })
  await heading(page,name+' final').click()
  await page.getByRole('textbox',{name:'Title',exact:true}).fill('Unsaved draft')
  await page.getByRole('button',{name:'Save',exact:true}).click()
  await expect(page.getByRole('textbox',{name:'Title',exact:true})).toHaveValue('Unsaved draft')
  await expect(page.getByRole('alert').filter({hasText:'Your draft is kept'})).toBeVisible()
  page.once('dialog', dialog => dialog.accept())
  await page.keyboard.press('Escape')
  paused = false
  await page.evaluate(()=>window.dispatchEvent(new Event('online')))
  await expect.poll(async () => (await api()).items.filter(t=>t.title.startsWith(name)).map(t=>t.title),{timeout:15000}).toEqual([name+' final'])
  expect(dropped).toBe(true)
  const task = (await api()).items.find(t=>t.title===name+' final')
  const remote = await context.request.patch('/api/tasks/'+task.id,{headers:{Authorization:'Bearer '+token},data:{title:name+' remote'}})
  expect(remote.ok()).toBe(true)
  await expect(heading(page,name+' remote')).toBeVisible()
  await expect(heading(observer,name+' remote')).toBeVisible()
  await page.screenshot({path:evidence+'/confirmed.png'})
  await writeFile(evidence+'/confirmed.aria.txt', await page.locator('main').ariaSnapshot())
  paused = true
  await rename(page, name+' remote', name+' attempted')
  const concurrent = await context.request.patch('/api/tasks/'+task.id,{headers:{Authorization:'Bearer '+token},data:{title:name+' canonical'}})
  expect(concurrent.ok()).toBe(true)
  paused = false
  await page.evaluate(()=>window.dispatchEvent(new Event('online')))
  await expect(heading(page,name+' canonical')).toBeVisible()
  await expect(page.getByRole('alert').filter({hasText:name+' attempted'})).toBeVisible()
  page.once('dialog', dialog => dialog.accept())
  await page.getByRole('button',{name:'Discard changes',exact:true}).click()
  await expect(page.getByRole('alert').filter({hasText:name+' attempted'})).toHaveCount(0)
  const other = await browser.newContext({baseURL})
  const bob = await other.newPage()
  await bob.goto('/dev-sync.html')
  await bob.getByText('Bob').click()
  await expect(heading(bob,'Update reading list')).toBeVisible()
  await expect(heading(bob,name+' canonical')).toHaveCount(0)
  await other.route('**/sync/battle-plan/commands', route => route.fulfill({status:503}))
  await rename(bob, 'Update reading list', 'Bob offline')
  const revoked = await bob.evaluate(async () => {
    const {access_token} = JSON.parse(localStorage.getItem('timebox-staging:' + location.origin + '/api'))
    return (await fetch('/api/account/sign-out-all',{method:'POST',headers:{Authorization:'Bearer '+access_token}})).ok
  })
  expect(revoked).toBe(true)
  await bob.evaluate(()=>window.dispatchEvent(new Event('online')))
  await expect(bob.getByText('Your session expired. Sign in again.')).toBeVisible()
  await expect.poll(()=>bob.evaluate(async () => {
    const [info] = (await indexedDB.databases()).filter(d=>d.name.includes(':battle:'))
    return new Promise(resolve=>{
      const request = indexedDB.open(info.name)
      request.onsuccess = () => {
        const count = request.result.transaction('planner').objectStore('planner').count()
        count.onsuccess = () => {request.result.close(); resolve(count.result)}
      }
    })
  })).toBe(0)
  await other.close()
  const final = (await api()).items.filter(row => row.title.startsWith(name))
  expect(final.map(row => row.title)).toEqual([name+' canonical'])
  await writeFile(evidence+'/result.json',JSON.stringify({id:task.id,title:final[0].title,dropped}))
  console.log('PASS',task.id,name+' canonical, conflict review, Bob isolation and forced erasure')
} catch (error) {
  console.log((await page.locator('body').innerText()).slice(0,900))
  throw error
} finally {await browser.close()}
