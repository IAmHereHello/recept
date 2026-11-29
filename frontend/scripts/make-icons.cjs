// Renders the app icons (koksmuts on green) to PNG with the pre-installed
// Playwright Chromium. Run once after changing the design:
//   node scripts/make-icons.cjs
// Output goes to public/ and is committed, so the Pi never needs Playwright.
const { chromium } = require('playwright')
const path = require('path')

const HAT = `<path d="M17 21a1 1 0 0 0 1-1v-5.35c0-.457.316-.844.727-1.041a4 4 0 0 0-2.134-7.589 5 5 0 0 0-9.186 0 4 4 0 0 0-2.134 7.588c.411.198.727.585.727 1.041V20a1 1 0 0 0 1 1Z"/><path d="M6 17h12"/>`

// scale = share of the canvas the 24px hat grid takes up
function svg(size, { scale, radius }) {
  const s = (size * scale) / 24
  const off = (size - 24 * s) / 2
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${size}" height="${size}" viewBox="0 0 ${size} ${size}">
    <rect width="${size}" height="${size}" rx="${size * radius}" fill="#16a34a"/>
    <g transform="translate(${off} ${off - s * 0.3}) scale(${s})" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${HAT}</g>
  </svg>`
}

const OUT = [
  ['icon-192.png', 192, { scale: 0.7, radius: 0.22 }],
  ['icon-512.png', 512, { scale: 0.7, radius: 0.22 }],
  // Maskable: full-bleed background, hat inside the 80% safe circle.
  ['icon-maskable-192.png', 192, { scale: 0.5, radius: 0 }],
  ['icon-maskable-512.png', 512, { scale: 0.5, radius: 0 }],
  ['apple-touch-icon.png', 180, { scale: 0.6, radius: 0 }],
]

;(async () => {
  const browser = await chromium.launch()
  const page = await browser.newPage()
  for (const [name, size, opts] of OUT) {
    await page.setViewportSize({ width: size, height: size })
    await page.setContent(`<style>html,body{margin:0;background:transparent}</style>${svg(size, opts)}`)
    await page.locator('svg').screenshot({ path: path.join(__dirname, '..', 'public', name), omitBackground: true })
    console.log('wrote', name)
  }
  await browser.close()
})()
