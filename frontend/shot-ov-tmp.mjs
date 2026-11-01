import { chromium } from 'playwright-core'
const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const r = await fetch(API + '/auth/login', {
  method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ email: 'admin', password: '123456' }),
})
const { access_token, refresh_token } = await r.json()
const browser = await chromium.launch({
  executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  args: ['--noproxy=*', '--no-sandbox'],
})
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } })
const reqs = []
page.on('response', (res) => {
  const u = res.url()
  if (/\/episodes\/|script-status/.test(u)) reqs.push(`${res.status()} ${u.replace('http://127.0.0.1:8000/api/v1','')}`)
})
await page.goto(BASE + '/', { waitUntil: 'domcontentloaded' })
await page.evaluate(([a, b]) => {
  localStorage.setItem('aidrama.access', a); localStorage.setItem('aidrama.refresh', b)
}, [access_token, refresh_token])
for (const pid of ['01M67ZBJ691XN0AW14J0SA8KZB', '01M67VA2T5SDD4R1T3HFXKMYD1']) {
  reqs.length = 0
  await page.goto(`${BASE}/projects/${pid}/script`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(4000)
  const tabs = await page.locator('#settings-overview button').allInnerTexts()
  console.log(pid, '| 设定总览按钮 =', JSON.stringify(tabs.slice(0, 6)))
  console.log('  请求数 =', reqs.length, '| 样例', reqs.slice(0, 4))
  const h2 = await page.locator('h2').allInnerTexts()
  console.log('  h2 =', JSON.stringify(h2))
}
await browser.close()
