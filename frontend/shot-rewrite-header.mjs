/** 截图验证：正文区头部「重写全部正文」入口 + 待写大纲区按钮 */
import { chromium } from 'playwright-core'

const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const PID = '01M67VA2T5SDD4R1T3HFXKMYD1'

const resp = await fetch(API + '/auth/login', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ email: 'admin', password: '123456' }),
})
const { access_token, refresh_token } = await resp.json()

const browser = await chromium.launch({
  executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  args: ['--noproxy=*', '--no-sandbox'],
})
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
page.on('pageerror', (e) => console.log('[pageerror]', String(e).slice(0, 300)))

await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' })
await page.evaluate(
  ([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  },
  [access_token, refresh_token]
)
await page.goto(`${BASE}/projects/${PID}/script`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)

await page.screenshot({ path: '/tmp/shots/rewrite-header.png' })

const btns = await page.locator('button').allInnerTexts()
console.log('=== 含「正文/大纲」的按钮 ===')
console.log(JSON.stringify(btns.filter((t) => /正文|大纲/.test(t) && t.length < 20)))

// 确认「重写全部正文」按钮的 title（会弹出说明）
const b = page.getByRole('button', { name: '重写全部正文' }).first()
console.log('重写按钮可见 =', await b.isVisible().catch(() => false))
console.log('title =', await b.getAttribute('title').catch(() => null))

await browser.close()
console.log('done')
