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

  // 智能体：右下浮动
  await page.click('button[title="智能体"]').catch((e) => console.log('agent?', e.message.slice(0, 50)))
  await page.waitForTimeout(1500)
  await page.screenshot({ path: '/tmp/fm-agent.png' })
  await page.click('button[title="关闭"]').catch(() => {})
  await page.waitForTimeout(300)

  // 资产：左侧面板
  await page.click('button[title="资产"]').catch((e) => console.log('assets?', e.message.slice(0, 50)))
  await page.waitForTimeout(1200)
  await page.screenshot({ path: '/tmp/fm-assets.png' })
  await page.click('button[title="关闭"]').catch(() => {})
  await page.waitForTimeout(300)

  // 导演台：顶部居中
  await page.click('button[title="导演台"]').catch((e) => console.log('director?', e.message.slice(0, 50)))
  await page.waitForTimeout(1200)
  await page.screenshot({ path: '/tmp/fm-director.png' })

  console.log('done')
  await browser.close()
}
main().catch((e) => { console.error(e); process.exit(1) })
