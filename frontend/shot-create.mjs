/** 验证：新建项目三步向导 + 智能体在画布上搭工作流（本地 mock LLM）。 */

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

  const tok = await (await fetch(`${API}/auth/login`, { method: 'POST', ...j({ email: 'shot@local.dev', password: 'shot12345' }) })).json()
  await page.goto(BASE)
  await page.evaluate(([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  }, [tok.access_token, tok.refresh_token])

  // ---------- A. 向导 ----------
  await page.goto(BASE, { waitUntil: 'networkidle' })
  await page.waitForTimeout(500)
  await page.screenshot({ path: `${OUT}/01-home.png` })

  await page.getByText('新建项目开始创作').click()
  await page.waitForTimeout(350)
  await page.screenshot({ path: `${OUT}/02-step1.png` })

  await page.getByRole('button', { name: '下一步' }).click()
  await page.waitForTimeout(250)
  const nameVal = await page.locator('input[placeholder="回魂验骨"]').inputValue()
  console.log('step2 name autofill:', JSON.stringify(nameVal))
  await page.getByRole('button', { name: '8s' }).click()
  await page.getByRole('button', { name: '90s' }).click()
  await page.screenshot({ path: `${OUT}/03-step2.png` })

  await page.getByRole('button', { name: '下一步' }).click()
  await page.waitForTimeout(250)
  await page.screenshot({ path: `${OUT}/04-step3.png` })

  await page.getByRole('button', { name: '创建项目' }).click()
  await page.waitForURL(/canvas=/, { timeout: 8000 })
  await page.waitForSelector('.react-flow__node', { timeout: 8000 })
  await page.waitForTimeout(900)
  const tplNodes = await page.locator('.react-flow__node').count()
  console.log('template canvas nodes:', tplNodes, '| url:', page.url().replace(BASE, ''))
  await page.screenshot({ path: `${OUT}/05-canvas-template.png` })

  // ---------- B. 智能体搭工作流 ----------
  await page.goto(BASE, { waitUntil: 'networkidle' })
  await page.getByText('让智能体搭').click()
  await page.waitForTimeout(300)
  await page.getByRole('button', { name: '下一步' }).click()
  await page.getByRole('button', { name: '下一步' }).click()
  await page.waitForTimeout(200)
  await page.screenshot({ path: `${OUT}/06-step3-agent.png` })
  await page.getByRole('button', { name: '创建项目' }).click()
  await page.waitForURL(/agent=1/, { timeout: 8000 })
  await page.waitForTimeout(700)
  await page.screenshot({ path: `${OUT}/07-empty-with-agent.png` })

  const ta = page.locator('textarea').last()
  await ta.fill('帮我搭一条 剧本 → 分镜图 → 视频 的工作流')
  await ta.press('Enter')

  // 等画布上真的长出节点（这一条就是“智能体建节点”的验收点）
  await page.waitForFunction(() => document.querySelectorAll('.react-flow__node').length >= 3, null, {
    timeout: 20000,
  })
  await page.waitForTimeout(1200)
  const agentNodes = await page.locator('.react-flow__node').count()
  const bubbles = await page.locator('.whitespace-pre-wrap').count()
  console.log('agent-created nodes:', agentNodes, '| message blocks:', bubbles)
  await page.screenshot({ path: `${OUT}/08-agent-built.png` })

  // 关掉智能体卡，看画布全貌
  await page.keyboard.press('Escape')
  const closeBtn = page.locator('button[title="关闭"]').first()
  if (await closeBtn.count()) await closeBtn.click()
  await page.waitForTimeout(500)
  await page.screenshot({ path: `${OUT}/09-canvas-after-agent.png` })

  await browser.close()
  console.log('done')
}

main().catch((e) => {
  console.error('FAILED:', e.message)
  process.exit(1)
})
