/** 验证画布页「脚本」弹窗里，剧本阅读页左右两栏独立滚动 + 章节头不被隐藏 */
import { chromium } from 'playwright-core'
import { readFileSync } from 'node:fs'

const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const PID = '01M65NY1BQSK9T7QYF20D8ZA5P'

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
await page.goto(`${BASE}/projects/${PID}`, { waitUntil: 'networkidle' })
await page.waitForTimeout(1200)

// 点画布顶栏「脚本」按钮（title=剧本）
const btn = page.locator('button[title="剧本"]')
await btn.first().click()
await page.waitForTimeout(1200)

const measure = () =>
  page.evaluate(() => {
    const root = document.querySelector('.absolute.inset-0.flex.min-h-0')
    const aside = root?.closest('.fixed.inset-0')?.querySelector('aside') ?? root?.querySelector('aside')
    const left = aside?.querySelector('div.overflow-y-auto')
    const right = root?.children[1]
    const epHeads = document.querySelectorAll('.absolute.inset-0.flex.min-h-0 h1, .absolute.inset-0.flex.min-h-0 header').length
    return {
      leftScrollH: left?.scrollHeight ?? 0,
      leftClientH: left?.clientHeight ?? 0,
      leftTop: left?.scrollTop ?? 0,
      rightScrollH: right?.scrollHeight ?? 0,
      rightClientH: right?.clientHeight ?? 0,
      rightTop: right?.scrollTop ?? 0,
      headers: epHeads,
    }
  })

const before = await measure()
console.log('弹窗初始:', JSON.stringify(before))

const box = await page.evaluate(() => {
  const right = document.querySelector('.absolute.inset-0.flex.min-h-0')?.children[1]
  const r = right.getBoundingClientRect()
  return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
})
await page.mouse.move(box.x, box.y)
await page.mouse.wheel(0, 1000)
await page.waitForTimeout(600)
const after = await measure()
console.log('滚右侧后:', JSON.stringify(after))

console.log('\n=== 弹窗结论 ===')
console.log('右侧滚动生效:', after.rightTop > before.rightTop + 100)
console.log('滚右侧时左侧目录不动:', after.leftTop === before.leftTop)
console.log('章节头(header)可见数(应>0):', after.headers)

await page.screenshot({ path: '/tmp/shots/scroll-indep-overlay.png' })
await browser.close()
