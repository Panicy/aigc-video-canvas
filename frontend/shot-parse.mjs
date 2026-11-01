/** 截图验证：导演台「粘贴剧本解析」→ 预览 → 落库 */
import { chromium } from 'playwright-core'

const BASE = 'http://127.0.0.1:5273'
const API = 'http://127.0.0.1:8000/api/v1'
const PID = '01M65JH1CX9ANBSMQKK3G3543V'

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
await page.goto(`${BASE}/`, { waitUntil: 'domcontentloaded' })
await page.evaluate(
  ([a, r]) => {
    localStorage.setItem('aidrama.access', a)
    localStorage.setItem('aidrama.refresh', r)
  },
  [access_token, refresh_token]
)

const SCRIPT = `夜宴图·第三集

场景一：沈家祠堂 晨
△ 天光刚亮，祠堂里香烟将尽。
沈砚秋：画在哪儿？
柳妈：不见了。只剩这幅《夜宴图》的赝品挂在原处。
他走近细看，赝品画心第七人处，墨色比别处新。

场景二：沈家大门 日
白先生转身离去，乌木折扇敲着手心。`

// 1. 打开导演台
await page.goto(`${BASE}/projects/${PID}/director`, { waitUntil: 'networkidle' })
await page.waitForTimeout(2500)

// 2. 展开解析面板
await page.getByRole('button', { name: '粘贴剧本解析' }).click()
await page.waitForTimeout(500)

// 3. 粘贴文本
await page.locator('textarea').first().fill(SCRIPT)
await page.waitForTimeout(300)

// 4. 解析
await page.getByRole('button', { name: '解析', exact: true }).click()
await page.waitForTimeout(2500)
await page.screenshot({ path: '/tmp/shots/parse-preview.png' })
const previewText = await page.locator('body').innerText()
console.log('=== 预览文本（前 700 字）===')
console.log(previewText.slice(0, 700))

// 5. 落库
const createBtn = page.getByRole('button', { name: /创建为第 \d+ 集/ })
if (await createBtn.isVisible()) {
  await createBtn.click()
  await page.waitForTimeout(3000)
  const afterText = await page.locator('body').innerText()
  console.log('=== 落库后分集列表 ===')
  const m = afterText.match(/第 \d+ 集[^\n]*/g)
  console.log(m ? m.slice(0, 8) : '(未捕获)')
  await page.screenshot({ path: '/tmp/shots/parse-done.png' })
} else {
  console.log('!! 没找到创建按钮')
}

await browser.close()
console.log('done')
