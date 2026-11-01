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
  const ACCESS = tok.access_token
  await page.goto(BASE)
  await page.evaluate(([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  }, [ACCESS, tok.refresh_token])

  const proj = (await api('/projects', { headers: { Authorization: `Bearer ${ACCESS}` } })).items?.[0]

  await page.goto(`${BASE}/`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1200)
  await page.screenshot({ path: '/tmp/sidebar-home.png' })

  if (proj) {
    await page.goto(`${BASE}/projects/${proj.id}`, { waitUntil: 'networkidle' })
    await page.waitForTimeout(1200)
    await page.screenshot({ path: '/tmp/sidebar-project.png' })
  }
  console.log('done', proj?.id)
  await browser.close()
}
main().catch((e) => { console.error(e); process.exit(1) })
