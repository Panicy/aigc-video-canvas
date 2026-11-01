/** 验证剧本阅读页「左侧目录」与「右侧正文」独立滚动 */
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
await page.goto(`${BASE}/projects/${PID}/script`, { waitUntil: 'networkidle' })
await page.waitForTimeout(1500)

// 测量左右两栏的滚动高度与初始 scrollTop
const measure = () =>
  page.evaluate(() => {
    const root = document.querySelector('.absolute.inset-0.flex.min-h-0')
    const aside = root?.querySelector('aside')
    const left = aside?.querySelector('div.overflow-y-auto') // 目录列表
    const right = root?.children[1] // 正文滚动容器
    return {
      leftScrollH: left?.scrollHeight ?? 0,
      leftClientH: left?.clientHeight ?? 0,
      leftTop: left?.scrollTop ?? 0,
      rightScrollH: right?.scrollHeight ?? 0,
      rightClientH: right?.clientHeight ?? 0,
      rightTop: right?.scrollTop ?? 0,
    }
  })

const before = await measure()
console.log('初始:', JSON.stringify(before))

// 把鼠标放到右侧正文区域，向下滚轮滚 800px
const box = await page.evaluate(() => {
  const right = document.querySelector('.absolute.inset-0.flex.min-h-0')?.children[1]
  const r = right.getBoundingClientRect()
  return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
})
await page.mouse.move(box.x, box.y)
await page.mouse.wheel(0, 800)
await page.waitForTimeout(600)
const afterRight = await measure()
console.log('滚右侧800后:', JSON.stringify(afterRight))

// 再把鼠标放到左侧目录区域，向下滚轮
const lbox = await page.evaluate(() => {
  const left = document.querySelector('.absolute.inset-0.flex.min-h-0')?.querySelector('aside div.overflow-y-auto')
  const r = left.getBoundingClientRect()
  return { x: r.x + r.width / 2, y: r.y + r.height / 2 }
})
await page.mouse.move(lbox.x, lbox.y)
await page.mouse.wheel(0, 400)
await page.waitForTimeout(500)
const afterLeft = await measure()
console.log('再滚左侧后:', JSON.stringify(afterLeft))

// 判定
const rightMoved = afterRight.rightTop > before.rightTop + 100
const leftUnmovedOnRightScroll = afterRight.leftTop === before.leftTop
const leftCanScroll = afterLeft.leftTop > afterRight.leftTop || afterLeft.leftTop > 0
console.log('\n=== 结论 ===')
console.log('右侧滚动生效:', rightMoved)
console.log('滚右侧时左侧目录不动:', leftUnmovedOnRightScroll)
console.log('左侧目录自身可滚动:', leftCanScroll)

await page.screenshot({ path: '/tmp/shots/scroll-indep.png' })
await browser.close()
