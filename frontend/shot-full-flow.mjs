/** 端到端截图验证：全本 12 集导入 → 前 3 集试读 → 一夜滚动阅读页 → 续写完整剧本 */
import { chromium } from 'playwright-core'
import { readFileSync } from 'node:fs'

const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const PID = '01M65NY1BQSK9T7QYF20D8ZA5P'
const SCRIPT = readFileSync('../scripts/demo_script_hubuhu.txt', 'utf-8')

const resp = await fetch(API + '/auth/login', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ email: 'admin', password: '123456' }),
})
const { access_token, refresh_token } = await resp.json()

const browser = await chromium.launch({
  executablePath: '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  args: ['--noproxy=*', '--no-sandbox'],
})
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
page.on('pageerror', (e) => console.log('!! pageerror:', e.message))
await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' })
await page.evaluate(
  ([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  },
  [access_token, refresh_token]
)

// 1. 导演台 → 粘贴剧本解析
await page.goto(`${BASE}/projects/${PID}/director`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)
await page.getByRole('button', { name: '粘贴剧本解析' }).click()
await page.waitForTimeout(500)
await page.locator('textarea').first().fill(SCRIPT)
await page.waitForTimeout(300)

// 2. 解析 → 预览（梗概 + 分集）
await page.getByRole('button', { name: '解析', exact: true }).click()
await page.waitForTimeout(3500)
await page.screenshot({ path: '/tmp/shots/full-parse-preview.png' })
const previewText = await page.locator('body').innerText()
console.log('=== 预览（截取 500 字）===')
console.log(previewText.slice(0, 500))

// 3. 先建前 3 集试读
const trialBtn = page.getByRole('button', { name: /先建前 \d+ 集试读/ })
if (await trialBtn.isVisible()) {
  await trialBtn.click()
  await page.waitForTimeout(6000)
  const afterText = await page.locator('body').innerText()
  const m = afterText.match(/已创建 \d+ 集[^\n]*/g)
  console.log('=== 试读创建结果 ===', m)
  await page.screenshot({ path: '/tmp/shots/full-trial-created.png' })
} else {
  console.log('!! 没找到试读按钮')
}

// 4. 剧本阅读页：一夜滚动 + 设定总览 + 续写条
await page.goto(`${BASE}/projects/${PID}/script`, { waitUntil: 'networkidle' })
await page.waitForTimeout(3000)
await page.screenshot({ path: '/tmp/shots/full-reader-top.png' })
const readerText = await page.locator('body').innerText()
console.log('=== 阅读页顶部（截取 600 字）===')
console.log(readerText.slice(0, 600))
console.log('续写条出现:', /生成完整剧本/.test(readerText))

// 5. 设定总览：逐个 tab 截图
await page.getByRole('button', { name: /^场景 \d+$/ }).click()
await page.waitForTimeout(400)
await page.screenshot({ path: '/tmp/shots/full-overview-scenes.png' })
await page.getByRole('button', { name: /^道具 \d+$/ }).click()
await page.waitForTimeout(400)
await page.screenshot({ path: '/tmp/shots/full-overview-props.png' })
await page.getByRole('button', { name: /^人物 \d+$/ }).click()
await page.waitForTimeout(400)

// 6. 滚到第 3 集看看章节分隔
await page.evaluate(() => {
  const nodes = [...document.querySelectorAll('section')]
  const ep3 = nodes.find((n) => n.textContent?.startsWith('第 3 集'))
  ep3?.scrollIntoView({ block: 'start' })
})
await page.waitForTimeout(1200)
await page.screenshot({ path: '/tmp/shots/full-reader-ep3.png' })

// 7. 点续写：生成完整剧本（剩余 9 集）
await page.evaluate(() => window.scrollTo(0, 0))
await page.waitForTimeout(600)
const contBtn = page.getByRole('button', { name: /生成完整剧本/ })
if (await contBtn.isVisible()) {
  await contBtn.click()
  console.log('续写中……')
  // 等 9 集建完（每集 upsert，留足时间）
  for (let i = 0; i < 30; i++) {
    await page.waitForTimeout(1000)
    const t = await page.locator('body').innerText()
    if (/全文完 · 共 12 集/.test(t)) break
  }
  await page.waitForTimeout(2000)
  await page.screenshot({ path: '/tmp/shots/full-reader-complete.png' })
  const finalText = await page.locator('body').innerText()
  console.log('最终态:', /全文完 · 共 12 集/.test(finalText) ? '12 集全本 ✓' : '未完成 ✗')
  console.log('续写条已消失:', !/生成完整剧本/.test(finalText))
} else {
  console.log('!! 没找到续写按钮')
}

await browser.close()
console.log('done')
