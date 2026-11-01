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

  // 新建一个图片节点（画布已有节点，直接再加一个干净的图节点）
  await page.click('button[title="添加图片节点"]').catch((e) => console.log('img?', e.message.slice(0, 50)))
  await page.waitForTimeout(900)

  // 选中并把画幅比例改为 9:16
  const imgNode = page.locator('.react-flow__node').filter({ hasText: '图片' }).last()
  await imgNode.click()
  await page.waitForTimeout(500)
  await page.click('button[title="画幅比例"]').catch((e) => console.log('ratio chip?', e.message.slice(0, 50)))
  await page.waitForTimeout(400)
  await page.screenshot({ path: '/tmp/r-debug.png' }).catch((e) => console.log('9:16?', e.message.slice(0, 50)))
  await page.waitForTimeout(400)
  await page.mouse.click(150, 700) // 取消选中
  await page.waitForTimeout(600)
  await page.screenshot({ path: '/tmp/r-image-916.png' })

  // 视频节点设为 1:1
  await page.click('button[title="添加视频节点"]').catch((e) => console.log('vid?', e.message.slice(0, 50)))
  await page.waitForTimeout(900)
  const vidNode = page.locator('.react-flow__node').filter({ hasText: '视频' }).last()
  await vidNode.click()
  await page.waitForTimeout(500)
  await page.click('button[title="视频参数"]').catch((e) => console.log('vidchip?', e.message.slice(0, 50)))
  await page.waitForTimeout(400)
  await page.click('button:has-text("1:1")').catch((e) => console.log('1:1?', e.message.slice(0, 50)))
  await page.waitForTimeout(400)
  await page.mouse.click(150, 850)
  await page.waitForTimeout(600)
  await page.screenshot({ path: '/tmp/r-video-11.png' })

  console.log('done')
  await browser.close()
}
main().catch((e) => { console.error(e); process.exit(1) })
