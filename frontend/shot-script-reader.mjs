/** 截图验证：剧本阅读页（独立路由 + 画布弹层按钮两条入口） */
import { chromium } from 'playwright-core'

const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const PID = '01M65JH1CX9ANBSMQKK3G3543V'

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
await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' })
await page.evaluate(
  ([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  },
  [access_token, refresh_token]
)

// 1. 独立路由
await page.goto(`${BASE}/projects/${PID}/script`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)
await page.screenshot({ path: '/tmp/shots/script-route.png' })
const t1 = await page.locator('body').innerText()
console.log('=== 独立路由文本（前 500 字）===')
console.log(t1.slice(0, 500))

// 2. 画布弹层按钮
await page.goto(`${BASE}/projects/${PID}`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)
const scriptBtn = page.getByRole('button', { name: '剧本' }).first()
if (await scriptBtn.isVisible()) {
  await scriptBtn.click()
  await page.waitForTimeout(2000)
  await page.screenshot({ path: '/tmp/shots/script-overlay.png' })
  console.log('弹层打开成功')
} else {
  console.log('!! 没找到「剧本」按钮')
}

await browser.close()
console.log('done')
