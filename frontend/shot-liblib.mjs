import { chromium } from 'playwright-core'

const CHROME = '/Users/xilanli/Library/Caches/ms-playwright/chromium-1208/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'

async function main() {
  const browser = await chromium.launch({
    executablePath: CHROME,
    headless: true,
    args: ['--no-sandbox', '--lang=zh-CN'],
  })
  const page = await browser.newPage({ viewport: { width: 1600, height: 950 }, deviceScaleFactor: 2 })
  page.setDefaultTimeout(45000)

  const shots = [
    ['https://liblib.tv/', '/tmp/liblib-home.png'],
    ['https://www.liblib.tv/', '/tmp/liblib-home2.png'],
  ]

  for (const [url, path] of shots) {
    try {
      await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 40000 })
      await page.waitForTimeout(6000)
      await page.screenshot({ path })
      console.log('saved', url, '->', path)
      break
    } catch (e) {
      console.log('fail', url, e.message.slice(0, 100))
    }
  }

  await browser.close()
}
main().catch((e) => { console.error(e); process.exit(1) })
