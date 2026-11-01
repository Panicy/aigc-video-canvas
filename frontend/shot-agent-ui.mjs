/** 截图验证：注入 token，看 Agent 页面 + 画布页（智能体创作成果） */
import { chromium } from 'playwright-core'

const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const PID = '01M65JH1CX9ANBSMQKK3G3543V'
const CID = '01M65JYA40FAA90F4ABYJQPB2E'

// API 登录拿 token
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

// 注入 token
await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' })
await page.evaluate(
  ([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  },
  [access_token, refresh_token]
)

// 1. Agent 页
await page.goto(`${BASE}/projects/${PID}/agent`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2800)
await page.screenshot({ path: '/tmp/shots/agent-page.png' })
const agentText = await page.locator('body').innerText()
console.log('=== Agent 页文本（前 600 字）===')
console.log(agentText.slice(0, 600))

// 2. 画布页
await page.goto(`${BASE}/projects/${PID}/canvas?canvas=${CID}`, { waitUntil: 'networkidle' })
await page.waitForTimeout(3000)
await page.screenshot({ path: '/tmp/shots/agent-canvas.png' })

await browser.close()
console.log('done')
