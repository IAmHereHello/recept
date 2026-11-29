// Helpers for the Boodschappen page (grouping, text for WhatsApp, dates).

export const NO_DEPT = 'Zonder afdeling'

export function addDays(iso, n) {
  const d = new Date(`${iso}T12:00:00`)
  d.setDate(d.getDate() + n)
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}

export function isWeek(van, tot) {
  return new Date(`${van}T12:00:00`).getDay() === 0 && addDays(van, 6) === tot
}

export function fmtDate(iso, opts = { day: 'numeric', month: 'short' }) {
  return new Date(`${iso}T12:00:00`).toLocaleDateString('nl-NL', opts)
}

export const euro = (v) => (v == null ? null : `€ ${v.toFixed(2).replace('.', ',')}`)

// Part of the main list? "Usually at home" lines only when put on the list.
export const onList = (l) => !l.meestal_in_huis || l.nodig

function lineLabel(l) {
  return `${l.hoeveelheid ? `${l.hoeveelheid} ` : ''}${l.naam}`
}

export function groupLines(data) {
  const groups = data.afdelingen.map(d => ({ key: d.id, naam: d.naam, lines: [] }))
  const byId = Object.fromEntries(groups.map(g => [g.key, g]))
  const none = { key: 'none', naam: NO_DEPT, lines: [] }
  const home = []
  for (const l of data.regels) {
    if (!onList(l)) { home.push(l); continue }
    ;(byId[l.afdeling_id] || none).lines.push(l)
  }
  const sortChecked = (ls) => [...ls].sort((a, b) => Number(a.afgevinkt) - Number(b.afgevinkt))
  return {
    groups: [...groups, none].filter(g => g.lines.length).map(g => ({ ...g, lines: sortChecked(g.lines) })),
    home: sortChecked(home),
  }
}

export function listAsText(data) {
  const { groups } = groupLines(data)
  const parts = [`Boodschappen ${fmtDate(data.van)} t/m ${fmtDate(data.tot)}`]
  for (const g of groups) {
    const open = g.lines.filter(l => !l.afgevinkt)
    if (!open.length) continue
    parts.push('', `*${g.naam}*`, ...open.map(l => `- ${lineLabel(l)}`))
  }
  return parts.join('\n')
}

