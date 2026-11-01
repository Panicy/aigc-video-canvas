import { chromium } from 'playwright-core'

const CHROME = '/Users/xilanli/Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'
const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'

async function api(path, opts = {}) {
  const r = await fetch(`${API}${path}`, opts)
  return r.json().catch(() => ({}))
}
const j = (body) => ({ headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })

async function main() {
  const browser = await chromium.launch({ executablePath: CHROME, headless: true, args: ['--no-sandbox'] })
  const page = await browser.newPage({ viewport: { width: 1512, height: 950 }, deviceScaleFactor: 2 })

  // 注册 / 登录临时账号
  let tok = await api('/auth/register', { method: 'POST', ...j({ email: 'shot@local.dev', password: 'shot12345', display_name: 'Shot' }) })
  if (tok.code === 'email_taken' || tok.detail) {
    tok = await api('/auth/login', { method: 'POST', ...j({ email: 'shot@local.dev', password: 'shot12345' }) })
  }
  console.log('register/login resp:', JSON.stringify(tok).slice(0, 160))
  const ACCESS = tok.access_token ?? tok.access
  const REFRESH = tok.refresh_token ?? tok.refresh
  console.log('token?', !!ACCESS)
  await page.goto(BASE)
  await page.evaluate(([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  }, [ACCESS, REFRESH])

  // 项目
  const projList = await api('/projects', { headers: { Authorization: `Bearer ${ACCESS}` } })
  console.log('projList', JSON.stringify(projList).slice(0, 160))
  let proj = projList.items?.[0]
  if (!proj) {
    const created = await api('/projects', { method: 'POST', headers: { Authorization: `Bearer ${ACCESS}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ name: '截图验证项目' }) })
    console.log('projCreate', JSON.stringify(created).slice(0, 200))
    proj = created
  }
  console.log('project', proj?.id)

  // 画布
  const canvList = await api(`/projects/${proj.id}/canvases`, { headers: { Authorization: `Bearer ${ACCESS}` } })
  let canv = canvList.items?.[0]
  if (!canv) {
    const created = await api(`/projects/${proj.id}/canvases`, { method: 'POST', headers: { Authorization: `Bearer ${ACCESS}`, 'Content-Type': 'application/json' }, body: JSON.stringify({ name: '画布1' }) })
    console.log('canvCreate', JSON.stringify(created).slice(0, 200))
    canv = created
  }
  console.log('canvas', canv?.id)

  await page.goto(`${BASE}/projects/${proj.id}/canvas`, { waitUntil: 'networkidle' })
  await page.waitForTimeout(1500)
  await page.screenshot({ path: '/tmp/canvas-empty.png' })
  console.log('saved empty')

  // 双击空白处加一个图片节点
  const box = await page.locator('.react-flow').boundingBox()
  await page.mouse.dblclick(box.x + box.width / 2 + 40, box.y + box.height / 2 - 40)
  await page.waitForTimeout(700)

  // 通过左栏加视频、文本节点
  await page.click('button[title="添加视频节点"]').catch((e) => console.log('video btn?', e.message))
  await page.waitForTimeout(400)
  await page.click('button[title="添加文本节点"]').catch((e) => console.log('text btn?', e.message))
  await page.waitForTimeout(900)

  await page.waitForTimeout(800)
  await page.screenshot({ path: '/tmp/canvas-nodes.png' })
  console.log('saved nodes')

  await browser.close()
}
main().catch((e) => { console.error(e); process.exit(1) })
