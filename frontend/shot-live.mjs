/** 截当前画布全貌：登录 admin → 直达画布 → 全屏截图 + 量每个节点的实际尺寸。 */
import { chromium } from 'playwright-core'

const CHROME =
  '/Users/xilanli/Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const PROJ = process.argv[2] || '01M63WTKB2W6V7W650VQJ18AFQ'
const CANV = process.argv[3] || '01M63WYSK2B3KC0K31CSG39TTR'
const OUT = process.argv[4] || '/tmp/canvas-now.png'

const j = (body) => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

async function main() {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1512, height: 950 }, deviceScaleFactor: 2 })
  page.on('pageerror', (e) => console.log('PAGE ERROR:', e.message))

  const tok = await (await fetch(`${API}/auth/login`, { method: 'POST', ...j({ email: 'admin', password: '123456' }) })).json()
  await page.goto(BASE)
  await page.evaluate(([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  }, [tok.access_token, tok.refresh_token])

  await page.goto(`${BASE}/projects/${PROJ}/canvas?canvas=${CANV}`, { waitUntil: 'networkidle' })
  await page.waitForSelector('.react-flow__node', { timeout: 15000 })
  await page.waitForTimeout(1200)

  // 缩到能看全
  const fit = page.locator('button[title*="适应"], button[title*="fit"], button[title*="全览"]').first()
  if (await fit.count()) await fit.click().catch(() => {})
  await page.waitForTimeout(900)
  await page.screenshot({ path: OUT })
  console.log('saved', OUT)

  const dims = await page.evaluate(() => {
    return Array.from(document.querySelectorAll('.react-flow__node')).map((n) => {
      const r = n.getBoundingClientRect()
      const t = n.querySelector('.text-\\[11px\\]')?.textContent ?? n.getAttribute('data-id')
      return { title: (t || '').slice(0, 18), w: Math.round(r.width), h: Math.round(r.height) }
    })
  })
  console.log('node viewport sizes (zoom-adjusted):')
  for (const d of dims) console.log(' ', d.w + 'x' + d.h, d.title)

  await browser.close()
}
main().catch((e) => {
  console.error('FAILED:', e.message)
  process.exit(1)
})
