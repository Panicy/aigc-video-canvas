/** 验证：新建向导的「计划集数」——自动识别 + 手动选 + 确认页展示 */
import { chromium } from 'playwright-core'

const CHROME =
  '/Users/xilanli/Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const OUT = '/tmp/shots'

const j = (body) => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

async function main() {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 2 })
  page.on('pageerror', (e) => console.log('PAGE ERROR:', e.message))

  const tok = await (await fetch(`${API}/auth/login`, { method: 'POST', ...j({ email: 'admin', password: '123456' }) })).json()
  await page.goto(BASE)
  await page.evaluate(([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  }, [tok.access_token, tok.refresh_token])

  await page.goto(BASE, { waitUntil: 'networkidle' })
  await page.waitForTimeout(400)

  // 打开向导，第一步填带「40 集」的想法
  await page.getByText('新建项目开始创作').click()
  await page.waitForTimeout(300)
  await page.locator('textarea').fill('民国盗墓短剧，40 集竖屏，每集 90 秒，冷调写实')
  await page.waitForTimeout(200)
  await page.screenshot({ path: `${OUT}/ep-step1-idea.png` })

  // 进第二步：集数应已被识别为 40
  await page.getByRole('button', { name: '下一步' }).click()
  await page.waitForTimeout(300)
  const epInput = page.locator('input[type="number"]').nth(1)
  console.log('从想法识别的集数 =', await epInput.inputValue())

  // 手动改成 24 集
  await page.getByRole('button', { name: '24 集' }).click()
  await page.waitForTimeout(150)
  console.log('手动选 24 集后 =', await epInput.inputValue())
  await page.screenshot({ path: `${OUT}/ep-step2-episodes.png` })

  // 确认页应展示「24 集」
  await page.getByRole('button', { name: '下一步' }).click()
  await page.waitForTimeout(300)
  const rows = await page.locator('text=集数').allInnerTexts()
  console.log('确认页集数行:', rows.join(' | '))
  await page.screenshot({ path: `${OUT}/ep-step3-confirm.png` })

  await browser.close()
}

main().catch((e) => {
  console.error(e)
  process.exit(1)
})
