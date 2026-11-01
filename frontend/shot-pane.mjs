import { chromium } from 'playwright-core'

const CHROME = '/Users/xilanli/Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'

async function api(path, opts = {}) {
  const r = await fetch(`${API}${path}`, opts)
  return r.json().catch(() => ({}))
}

async function main() {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1512, height: 950 }, deviceScaleFactor: 2 })

  const tok = await api('/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email: 'shot@local.dev', password: 'shot12345' }),
  })
  await page.goto(BASE)
  await page.evaluate(([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  }, [tok.access_token, tok.refresh_token])

  const proj = (await api('/projects', { headers: { Authorization: `Bearer ${tok.access_token}` } })).items?.[0]
  await page.goto(`${BASE}/projects/${proj.id}`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1500)

  // 1) 双击画布空白处 → 添加节点菜单
  await page.mouse.dblclick(900, 500)
  await page.waitForTimeout(600)
  await page.screenshot({ path: '/tmp/b1-dblmenu.png' })

  // 2) 菜单里点「文本」→ 在双击位置建节点
  await page.click('button:has-text("文本")').catch((e) => console.log('text?', e.message.slice(0, 60)))
  await page.waitForTimeout(900)

  // 3) 打开左侧面板 → 画布 tab（分组列表）
  await page.click('button[title="资产"]').catch((e) => console.log('assets?', e.message.slice(0, 60)))
  await page.waitForTimeout(600)
  await page.screenshot({ path: '/tmp/b2-panel-canvases.png' })

  // 4) 切到资产 tab
  await page.click('button:has-text("资产")').catch(() => {})
  await page.waitForTimeout(800)
  await page.screenshot({ path: '/tmp/b3-panel-assets.png' })

  console.log('done')
  await browser.close()
}
main().catch((e) => { console.error(e); process.exit(1) })
