// Small Dutch display helpers shared by Home and Fitness.

export function fmtKg(v, digits = 1) {
  if (v == null) return '–'
  return v.toLocaleString('nl-NL', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}

export function fmtDate(iso, opts = { weekday: 'short', day: 'numeric', month: 'short' }) {
  return new Date(iso + 'T12:00:00').toLocaleDateString('nl-NL', opts)
}

// "1,5 kg eraf" / "0,3 kg erbij" / "nog geen weging"
export function lostText(person) {
  if (person.huidig_kg == null) return 'nog geen weging'
  const k = person.kwijt_kg
  if (!k) return 'gelijk sinds de start'
  return k > 0 ? `${fmtKg(k)} kg eraf sinds de start` : `${fmtKg(-k)} kg erbij sinds de start`
}
