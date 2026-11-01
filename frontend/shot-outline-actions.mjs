/** 截图验证：剧本页「分集大纲」区的清空 / 重出按钮 */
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

const heads = await page.locator('h2').allInnerTexts()
console.log('=== h2 列表 ===', JSON.stringify(heads))

const btns = await page.locator('button').allInnerTexts()
console.log('=== 含「大纲」的按钮 ===', JSON.stringify(btns.filter((t) => t.includes('大纲'))))

// 直接滚到那个 h2（用 CSS 选择器 + 文本过滤，避开 role 匹配）
const h = page.locator('h2', { hasText: '待写大纲' }).first()
console.log('h2 count =', await page.locator('h2', { hasText: '待写大纲' }).count())
await h.scrollIntoViewIfNeeded({ timeout: 8000 })
await page.waitForTimeout(600)
await page.screenshot({ path: '/tmp/shots/outline-actions.png' })

const heading = h.locator('xpath=..')
console.log('=== 标题行 ===', (await heading.innerText()).replace(/\n/g, ' | '))

await browser.close()
console.log('done')
