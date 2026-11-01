/** 放大截设定区（角色/场景/道具）与段区，确认比例与对齐。 */
import { chromium } from 'playwright-core'

const CHROME =
  '/Users/xilanli/Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const PROJ = '01M63WTKB2W6V7W650VQJ18AFQ'
const CANV = '01M63WYSK2B3KC0K31CSG39TTR'
const j = (b) => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(b) })

const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox'] })
const page = await browser.newPage({ viewport: { width: 1512, height: 950 }, deviceScaleFactor: 2 })
const tok = await (await fetch(`${API}/auth/login`, { method: 'POST', ...j({ email: 'admin', password: '123456' }) })).json()
await page.goto(BASE)
await page.evaluate(([a, r]) => {
  localStorage.setItem('aidrama.access', a)
  localStorage.setItem('aidrama.refresh', r)
}, [tok.access_token, tok.refresh_token])
await page.goto(`${BASE}/projects/${PROJ}/canvas?canvas=${CANV}`, { waitUntil: 'networkidle' })
await page.waitForSelector('.react-flow__node', { timeout: 15000 })
await page.waitForTimeout(1200)

// 选中一个角色节点，看画幅是否 16:9
const roleLabel = page.locator('.react-flow__node', { hasText: '角色 · 林渊' }).first()
await roleLabel.click()
await page.waitForTimeout(500)
await page.screenshot({ path: '/tmp/preset-role.png', clip: { x: 0, y: 60, width: 900, height: 490 } })

// 只截设定区：把视口缩放到 1 再看
await page.evaluate(() => {
  const vp = document.querySelector('.react-flow__viewport')
  if (vp) vp.style.transform = 'translate(200px, 520px) scale(1)'
})
await page.waitForTimeout(600)
await page.screenshot({ path: '/tmp/preset-settings.png', clip: { x: 120, y: 100, width: 760, height: 500 } })
await browser.close()
console.log('saved')
