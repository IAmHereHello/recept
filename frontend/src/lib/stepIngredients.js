// Ingredient quantities inside step text.
//
// A step can name ingredients in two ways:
//   1. Tagged (new recipes): "Fruit de @[rode ui] glazig" or, with its own
//      quantity, "Voeg @[suiker|100 g] toe". Typed with @ in the step editor.
//   2. Plain text (old recipes): the ingredient names are matched in the text
//      ("boter" finds "koude boter", "uien" finds "ui").
// A step that contains at least one tag is never auto-matched, so quantities
// are never shown twice.

export const TAG_REGEX = /@\[([^\]|\n]+)(?:\|([^\]\n]*))?\]/g

export function normName(text) {
  return String(text || '').trim().toLowerCase().replace(/\s+/g, ' ')
}

export function hasTags(text) {
  return new RegExp(TAG_REGEX.source).test(text || '')
}

// The step text with tags replaced by the plain ingredient name, for places
// that show plain text (the print sheet, timer parsing).
export function plainStepText(text) {
  return String(text || '').replace(TAG_REGEX, (_, name) => name.trim())
}

// Every tag in a text: [{ name, amount }]
export function tagsIn(text) {
  return [...String(text || '').matchAll(TAG_REGEX)].map(m => ({
    name: m[1].trim(),
    amount: m[2] != null && m[2].trim() ? m[2].trim() : null,
  }))
}

// Tags whose name is not (or no longer) in the ingredient list.
export function unknownTags(steps, ingredients) {
  const known = new Set((ingredients || []).map(i => normName(i.name)).filter(Boolean))
  const missing = []
  for (const s of steps || []) {
    for (const t of tagsIn(s.description)) {
      if (!known.has(normName(t.name)) && !missing.includes(t.name)) missing.push(t.name)
    }
  }
  return missing
}

// Renames "@[old]" / "@[old|…]" to the new name (case-insensitive on old).
export function renameTag(text, oldName, newName) {
  const oldKey = normName(oldName)
  const next = String(newName || '').trim()
  if (!oldKey || !next || oldKey === normName(next)) return text
  return String(text || '').replace(TAG_REGEX, (whole, name, amount) =>
    normName(name) === oldKey ? `@[${next}${amount != null ? `|${amount}` : ''}]` : whole)
}

// ---------- quantities ----------

const UNICODE_FRACTIONS = { '½': 0.5, '¼': 0.25, '¾': 0.75, '⅓': 1 / 3, '⅔': 2 / 3, '⅛': 0.125 }

// "250", "0,5", "1/2", "1 1/2", "1½", "½" -> number. Anything else -> null.
export function parseAmount(raw) {
  if (raw == null) return null
  let s = String(raw).trim().replace(',', '.')
  if (!s) return null
  let extra = 0
  const last = s.slice(-1)
  if (UNICODE_FRACTIONS[last] != null) {
    extra = UNICODE_FRACTIONS[last]
    s = s.slice(0, -1).trim()
    if (!s) return extra
  }
  let m = s.match(/^(\d+(?:\.\d+)?)$/)
  if (m) return Number(m[1]) + extra
  m = s.match(/^(\d+)\/(\d+)$/)
  if (m && Number(m[2]) > 0 && !extra) return Number(m[1]) / Number(m[2])
  m = s.match(/^(\d+)\s+(\d+)\/(\d+)$/)
  if (m && Number(m[3]) > 0 && !extra) return Number(m[1]) + Number(m[2]) / Number(m[3])
  return null
}

export function formatAmount(n) {
  const whole = Math.floor(n + 1e-9)
  const frac = n - whole
  const fracs = [[0.25, '¼'], [0.5, '½'], [0.75, '¾'], [1 / 3, '⅓'], [2 / 3, '⅔']]
  for (const [v, sym] of fracs) {
    if (Math.abs(frac - v) < 0.01) return whole ? `${whole}${sym}` : sym
  }
  const rounded = n >= 10 ? Math.round(n) : Math.round(n * 100) / 100
  return String(rounded).replace('.', ',')
}

// Scales a quantity text by factor. A plain number (or fraction) is scaled;
// text with a leading number and a unit ("100 g") scales the number; anything
// else ("naar smaak", "2-3") stays as it is.
export function scaleText(text, factor) {
  const t = String(text ?? '').trim()
  if (!t || !factor || Math.abs(factor - 1) < 0.001) return t
  const n = parseAmount(t)
  if (n != null) return formatAmount(n * factor)
  const m = t.match(/^(\d+(?:[.,]\d+)?(?:\s+\d+\/\d+|\/\d+)?|\d*[½¼¾⅓⅔⅛])\s*([^\d\s-].*)$/)
  if (m) {
    const lead = parseAmount(m[1])
    if (lead != null) return `${formatAmount(lead * factor)} ${m[2]}`
  }
  return t
}

// "250 g", "1 stuks", "snufje", "" for an ingredient row.
export function ingredientQuantity(ing, factor = 1) {
  if (!ing) return ''
  const amount = ing.amount != null && String(ing.amount).trim() ? scaleText(ing.amount, factor) : ''
  const unit = (ing.unit || '').trim()
  return [amount, unit].filter(Boolean).join(' ')
}

// ---------- plain-text matching (old recipes) ----------

// Words that describe an ingredient rather than name it; "koude boter" can be
// found as "boter" in a step.
const STOP_WORDS = new Set([
  'blokjes', 'plakjes', 'reepjes', 'stukjes', 'snippers', 'partjes', 'schijfjes',
  'naar', 'smaak', 'extra', 'vierge', 'stuks', 'stuk', 'blik', 'pak', 'zak',
  'gram', 'theelepel', 'eetlepel', 'snufje', 'scheutje', 'teentje', 'teentjes',
])

// Singular/plural spellings of one word, so "ui" finds "uien" and back.
export function wordForms(word) {
  const w = word.toLowerCase()
  const forms = new Set([w])
  const vowels = 'aeiou'
  // plural -> singular
  if (w.endsWith("'s")) forms.add(w.slice(0, -2))
  if (w.endsWith('eren') && w.length > 5) forms.add(w.slice(0, -4)) // eieren -> ei
  if (w.endsWith('en') && w.length > 4) {
    let stem = w.slice(0, -2)
    if (stem.length >= 2 && stem.at(-1) === stem.at(-2) && !vowels.includes(stem.at(-1))) stem = stem.slice(0, -1) // erwten? kippen -> kip
    forms.add(stem)
    // tomaten -> tomaat, bonen -> boon (open syllable gets a double vowel)
    const m = stem.match(/^(.*[^aeiou])([aeou])([^aeiou])$/)
    if (m) forms.add(`${m[1]}${m[2]}${m[2]}${m[3]}`)
  }
  if (w.endsWith('s') && !w.endsWith('ss') && w.length > 3) forms.add(w.slice(0, -1))
  // singular -> plural
  forms.add(`${w}en`)
  forms.add(`${w}s`)
  if (vowels.includes(w.at(-1))) forms.add(`${w}'s`)
  if (w === 'ei') forms.add('eieren')
  const dbl = w.match(/^(.*)([aeou])\2([^aeiou])$/) // tomaat -> tomaten, boon -> bonen
  if (dbl) forms.add(`${dbl[1]}${dbl[2]}${dbl[3]}en`)
  if (/[^aeiou][aeiou][^aeiouwy]$/.test(w)) forms.add(`${w}${w.at(-1)}en`) // kip -> kippen
  return [...forms]
}

// The names an ingredient can be found by in step text, longest first.
function matchNames(name) {
  const head = normName(String(name).split(/[,(]/)[0].split(/\s(?:in|voor|om|van|naar)\s/)[0])
  if (!head) return []
  const words = head.split(' ')
  const out = new Set()
  const last = words[words.length - 1]
  const prefix = words.slice(0, -1).join(' ')
  for (const f of wordForms(last)) out.add(prefix ? `${prefix} ${f}` : f)
  if (words.length > 1 && last.length >= 3 && !STOP_WORDS.has(last)) {
    for (const f of wordForms(last)) out.add(f)
  }
  return [...out].sort((a, b) => b.length - a.length)
}

const LETTER = /[\p{L}\p{N}]/u

function escapeRegex(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function autoSegments(text, ingredients, factor) {
  const candidates = []
  ingredients.forEach((ing, idx) => {
    if (!ing?.name) return
    for (const n of matchNames(ing.name)) candidates.push({ n, idx })
  })
  candidates.sort((a, b) => b.n.length - a.n.length)
  const lower = text.toLowerCase()
  const taken = [] // [start, end, idx]
  const usedIngredients = new Set()
  for (const { n, idx } of candidates) {
    if (usedIngredients.has(idx)) continue
    const re = new RegExp(escapeRegex(n), 'g')
    let m
    while ((m = re.exec(lower))) {
      const start = m.index
      const end = start + n.length
      if ((start > 0 && LETTER.test(lower[start - 1])) || (end < lower.length && LETTER.test(lower[end]))) continue
      if (taken.some(([s, e]) => start < e && end > s)) continue
      taken.push([start, end, idx])
      usedIngredients.add(idx)
      break
    }
  }
  taken.sort((a, b) => a[0] - b[0])
  const segs = []
  let pos = 0
  for (const [s, e, idx] of taken) {
    if (s > pos) segs.push({ type: 'text', text: text.slice(pos, s) })
    segs.push({ type: 'ingredient', text: text.slice(s, e), quantity: ingredientQuantity(ingredients[idx], factor) })
    pos = e
  }
  if (pos < text.length) segs.push({ type: 'text', text: text.slice(pos) })
  return segs
}

function tagSegments(text, ingredients, factor) {
  const byName = new Map()
  for (const ing of ingredients) if (ing?.name) byName.set(normName(ing.name), ing)
  const segs = []
  let pos = 0
  for (const m of text.matchAll(TAG_REGEX)) {
    if (m.index > pos) segs.push({ type: 'text', text: text.slice(pos, m.index) })
    const name = m[1].trim()
    const ing = byName.get(normName(name))
    const own = m[2] != null && m[2].trim() ? m[2].trim() : null
    if (!ing) {
      segs.push({ type: 'text', text: name })
    } else {
      const quantity = own ? scaleText(own, factor) : ingredientQuantity(ing, factor)
      segs.push({ type: 'ingredient', text: name, quantity })
    }
    pos = m.index + m[0].length
  }
  if (pos < text.length) segs.push({ type: 'text', text: text.slice(pos) })
  return segs
}

// Splits step text into [{type:'text', text}] and
// [{type:'ingredient', text, quantity}] parts. factor scales quantities.
export function stepSegments(text, ingredients, factor = 1) {
  const t = String(text || '')
  const list = ingredients || []
  return hasTags(t) ? tagSegments(t, list, factor) : autoSegments(t, list, factor)
}
