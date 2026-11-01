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

  // 保证有两个节点
  let n = await page.locator('.react-flow__node').count()
  while (n < 2) {
    await page.click(n === 0 ? 'button[title="添加视频节点"]' : 'button[title="添加图片节点"]').catch(() => {})
    await page.waitForTimeout(800)
    n = await page.locator('.react-flow__node').count()
  }

  // 1) 点选视频节点 → 参数弹窗 UI
  const videoNode = page.locator('.react-flow__node').filter({ hasText: '视频' }).first()
  await videoNode.click()
  await page.waitForTimeout(700)
  await page.screenshot({ path: '/tmp/n1-popup.png' })

  // 取消选中
  await page.mouse.click(200, 500)
  await page.waitForTimeout(400)

  // 2) 左键框选两个节点
  const box = await page.locator('.react-flow').boundingBox()
  const n1 = await page.locator('.react-flow__node').first().boundingBox()
  const n2 = await page.locator('.react-flow__node').nth(1).boundingBox()
  const x1 = Math.min(n1.x, n2.x) - 30
  const y1 = Math.min(n1.y, n2.y) - 30
  const x2 = Math.max(n1.x + n1.width, n2.x + n2.width) + 30
  const y2 = Math.max(n1.y + n1.height, n2.y + n2.height) + 30
  await page.mouse.move(Math.max(x1, box.x + 5), Math.max(y1, box.y + 5))
  await page.mouse.down()
  await page.mouse.move(x2, y2, { steps: 8 })
  await page.mouse.up()
  await page.waitForTimeout(700)
  await page.screenshot({ path: '/tmp/n2-multiselect.png' })

  // 3) 工具条「新建节点」→ 菜单
  await page.click('button:has-text("新建节点")').catch((e) => console.log('newnode?', e.message.slice(0, 60)))
  await page.waitForTimeout(500)
  await page.screenshot({ path: '/tmp/n3-menu.png' })

  // 4) 选「视频生成」→ 新节点 + 自动连线
  await page.click('button:has-text("视频生成")').catch((e) => console.log('pick?', e.message.slice(0, 60)))
  await page.waitForTimeout(1200)
  await page.screenshot({ path: '/tmp/n4-created.png' })

  console.log('done')
  await browser.close()
}
main().catch((e) => { console.error(e); process.exit(1) })
