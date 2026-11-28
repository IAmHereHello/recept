import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { HealthBadge } from '../components/HealthBadge'
import { PlanConflictDialog } from '../components/PlanConflictDialog'
import { getUser } from '../lib/user'
import {
  ChevronLeft, ChevronRight, Sparkles, Lock, Unlock, ShoppingCart, X, ChefHat, Snowflake, RefreshCw, CalendarPlus, Heart, Upload
} from 'lucide-react'

// A planning week runs Sunday through Saturday.
const DAYS = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat']
const DAY_LABELS = { mon: 'Maandag', tue: 'Dinsdag', wed: 'Woensdag', thu: 'Donderdag', fri: 'Vrijdag', sat: 'Zaterdag', sun: 'Zondag' }
const SLOTS = ['ontbijt', 'lunch', 'diner', 'snack']
const SLOT_LABELS = { ontbijt: 'Ontbijt', lunch: 'Lunch', diner: 'Diner', snack: 'Snack' }

function getSunday(d) {
  const date = new Date(d)
  date.setHours(12, 0, 0, 0)
  date.setDate(date.getDate() - date.getDay())
  return date
}

// Local calendar date (toISOString would shift to UTC and can flip the day).
function toISO(d) {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function fmtPortion(n) {
  return String(n ?? 1).replace('.', ',')
}

function addWeeks(d, n) {
  const next = new Date(d)
  next.setDate(next.getDate() + n * 7)
  return next
}

function dayISO(weekDate, day) {
  const d = new Date(weekDate)
  d.setDate(d.getDate() + DAYS.indexOf(day))
  return toISO(d)
}

export function Planner() {
  const [weekDate, setWeekDate] = useState(() => getSunday(new Date()))
  const weekStart = toISO(weekDate)
  const [plan, setPlan] = useState({})
  const [suggestions, setSuggestions] = useState(null)
  const [rejected, setRejected] = useState([]) // recipe ids rejected this suggestion round
  const [suggestBusy, setSuggestBusy] = useState(false)
  const [recipes, setRecipes] = useState([])
  const [picker, setPicker] = useState(null) // { day, slot, mode: 'main' | 'side' | 'log' }
  const [vegOnly, setVegOnly] = useState(false)
  const [loading, setLoading] = useState(true)
  const [grocery, setGrocery] = useState(null)
  const [search, setSearch] = useState('')
  const [shareStatus, setShareStatus] = useState('')
  const [freezerConsumeTarget, setFreezerConsumeTarget] = useState(null) // { day, slot, freezerItemId, portions }
  const [planConflict, setPlanConflict] = useState(null)
  const me = getUser()

  useEffect(() => {
    setLoading(true)
    Promise.all([
      api.getWeek(weekStart).then(setPlan),
      api.getRecipes().then(setRecipes),
    ]).finally(() => setLoading(false))
    setSuggestions(null)
    setRejected([])
  }, [weekStart])

  const visibleSuggestionIds = () =>
    Object.values(suggestions || {}).filter(Boolean).map(s => s.id)

  async function suggest() {
    setSuggestBusy(true)
    try {
      setRejected([])
      setSuggestions(await api.suggestWeek(weekStart, vegOnly, []))
    } finally {
      setSuggestBusy(false)
    }
  }

  async function reroll() {
    setSuggestBusy(true)
    try {
      const nextRejected = [...new Set([...rejected, ...visibleSuggestionIds()])]
      setRejected(nextRejected)
      setSuggestions(await api.suggestWeek(weekStart, vegOnly, nextRejected))
    } finally {
      setSuggestBusy(false)
    }
  }

  async function rerollDay(day) {
    const current = suggestions?.[day]
    const exclude = [...new Set([...rejected, ...visibleSuggestionIds()])]
    const pick = await api.suggestDay(weekStart, day, vegOnly, exclude)
    if (current) setRejected(r => [...new Set([...r, current.id])])
    setSuggestions(s => ({ ...s, [day]: pick }))
  }

  async function refetchWeek() {
    setPlan(await api.getWeek(weekStart))
  }

  async function logMeal(day, recipe) {
    const res = await api.logMeal({
      recipe_id: recipe.id,
      cooked_at: dayISO(weekDate, day),
      cooked_by: me,
    })
    setPicker(null)
    if (res.plan_conflict) setPlanConflict(res.plan_conflict)
    else await refetchWeek()
  }

  function slotEntry(day, slot) {
    return plan?.[day]?.[slot] || null
  }

  function setSlotState(day, slot, value) {
    setPlan(p => ({ ...p, [day]: { ...(p[day] || {}), [slot]: value } }))
  }

  function bodyFor(entry, overrides = {}) {
    return {
      recipe_id: entry?.recipe_id ?? null,
      portions_michael: entry?.portions_michael ?? 1,
      portions_rachel: entry?.portions_rachel ?? 1,
      locked: Boolean(entry?.locked),
      freezer_item_id: entry?.freezer_item_id ?? null,
      ...overrides,
    }
  }

  async function applySuggestion(day) {
    const s = suggestions?.[day]
    if (!s) return
    const freezerItemId = s.from_freezer ? s.freezer_item_id : null
    const body = bodyFor(slotEntry(day, 'diner'), { recipe_id: s.id, locked: false, freezer_item_id: freezerItemId })
    await api.setSlot(weekStart, day, 'diner', body)
    if (freezerItemId) {
      // Suggestions only carry portions_remaining, not the full freezer batch
      // shape get_week() attaches (portions_total/expires_at) — refetch that
      // day's info from the source of truth rather than guessing it locally.
      const week = await api.getWeek(weekStart)
      setPlan(p => ({ ...p, [day]: week[day] }))
    } else {
      setSlotState(day, 'diner', { ...body, recipe_name: s.name, sides: slotEntry(day, 'diner')?.sides || [] })
    }
  }

  async function applyAllSuggestions() {
    await Promise.all(DAYS.filter(day => suggestions?.[day]).map(day => applySuggestion(day)))
  }

  async function toggleLock(day, slot) {
    const entry = slotEntry(day, slot)
    if (!entry?.recipe_id) return
    await api.setSlot(weekStart, day, slot, bodyFor(entry, { locked: !entry.locked }))
    setSlotState(day, slot, { ...entry, locked: !entry.locked })
  }

  async function clearSlot(day, slot) {
    await api.clearSlot(weekStart, day, slot)
    setSlotState(day, slot, null)
  }

  async function pickRecipe(day, slot, recipe) {
    const entry = slotEntry(day, slot)
    const body = bodyFor(entry, { recipe_id: recipe.id, locked: false, freezer_item_id: null })
    await api.setSlot(weekStart, day, slot, body)
    setSlotState(day, slot, { ...body, recipe_name: recipe.name, sides: entry?.sides || [] })
    setPicker(null)
  }

  async function changePortion(day, slot, who, value) {
    const entry = slotEntry(day, slot)
    const n = Number(String(value).replace(',', '.'))
    if (!entry?.recipe_id || !Number.isFinite(n) || n < 0 || n > 20) return
    const key = who === 'michael' ? 'portions_michael' : 'portions_rachel'
    if (entry[key] === n) return
    await api.setSlot(weekStart, day, slot, bodyFor(entry, { [key]: n }))
    setSlotState(day, slot, { ...entry, [key]: n })
  }

  async function addSide(day, slot, recipe) {
    await api.addSideDish(weekStart, day, slot, recipe.id)
    const entry = slotEntry(day, slot)
    setSlotState(day, slot, {
      ...(entry || { recipe_id: null, locked: false, portions_michael: 1, portions_rachel: 1 }),
      sides: [...(entry?.sides || []), { recipe_id: recipe.id, recipe_name: recipe.name }],
    })
    setPicker(null)
  }

  async function removeSide(day, slot, recipeId) {
    await api.removeSideDish(weekStart, day, slot, recipeId)
    const entry = slotEntry(day, slot)
    const sides = (entry?.sides || []).filter(s => s.recipe_id !== recipeId)
    setSlotState(day, slot, !entry?.recipe_id && sides.length === 0 ? null : { ...entry, sides })
  }

  async function submitFreezerConsume() {
    const portions = Number(freezerConsumeTarget.portions)
    if (!portions || portions <= 0) return
    const { day, slot, freezerItemId } = freezerConsumeTarget
    const updated = await api.consumeFreezerItem(freezerItemId, { portions })
    const entry = slotEntry(day, slot)
    setSlotState(day, slot, updated
      ? { ...entry, freezer: { portions_remaining: updated.portions_remaining, portions_total: updated.portions_total, expires_at: updated.expires_at } }
      : { ...entry, freezer_item_id: null, freezer: null })
    setFreezerConsumeTarget(null)
  }

  function selectPickerRecipe(r) {
    if (picker.mode === 'side') return addSide(picker.day, picker.slot, r)
    if (picker.mode === 'log') return logMeal(picker.day, r)
    return pickRecipe(picker.day, picker.slot, r)
  }

  async function loadGrocery() {
    const data = await api.getGroceries(weekStart)
    setGrocery(data)
  }

  function groceryText() {
    return 'Boodschappen\n' + grocery.items
      .map(i => `- ${i.quantity ? `${i.quantity} ` : ''}${i.name}`)
      .join('\n')
  }

  function flashShareStatus(msg) {
    setShareStatus(msg)
    setTimeout(() => setShareStatus(''), 2500)
  }

  // navigator.clipboard only exists on https/localhost. The Pi serves plain
  // http on the home network, so fall back to the old execCommand trick.
  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text)
        return true
      } catch { /* fall through to execCommand */ }
    }
    const ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    let ok = false
    try { ok = document.execCommand('copy') } catch { ok = false }
    document.body.removeChild(ta)
    return ok
  }

  async function copyGrocery() {
    const ok = await copyText(groceryText())
    flashShareStatus(ok ? 'Gekopieerd naar klembord' : 'Kopiëren mislukt')
  }

  async function shareGrocery() {
    const text = groceryText()
    if (!navigator.share) {
      // No share sheet (http, or desktop browser): copying is the next best thing.
      const ok = await copyText(text)
      flashShareStatus(ok ? 'Gekopieerd naar klembord' : 'Delen niet ondersteund op dit apparaat')
      return
    }
    try {
      await navigator.share({ text })
      flashShareStatus('Gedeeld')
    } catch (err) {
      if (err.name !== 'AbortError') flashShareStatus('Delen mislukt')
    }
  }

  function formatWeek() {
    const end = new Date(weekDate)
    end.setDate(end.getDate() + 6)
    return `${weekDate.toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' })} – ${end.toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' })}`
  }

  // Main-dish picker: dinner excludes side dishes and baking; other slots
  // allow baking (e.g. a snack). Recipes tagged for this slot come first.
  const pickerRecipes = recipes.filter(r =>
    r.name.toLowerCase().includes(search.toLowerCase()) &&
    (!vegOnly || r.is_vegetarian) &&
    (picker?.mode === 'side'
      ? r.is_side_dish
      : !r.is_side_dish && (picker?.slot !== 'diner' && picker?.mode !== 'log' ? true : !r.is_baking))
  ).sort((a, b) => {
    const slot = picker?.mode === 'log' ? 'diner' : picker?.slot
    return Number((b.tags || []).includes(slot)) - Number((a.tags || []).includes(slot))
  })

  const PICKER_TITLE = { side: 'Kies bijgerecht', log: 'Wat hebben jullie gegeten?', main: 'Kies gerecht' }
  const pickerTitle = (p) => p.mode === 'main' && p.slot !== 'diner' ? `Kies ${SLOT_LABELS[p.slot].toLowerCase()}` : (PICKER_TITLE[p.mode] || 'Kies gerecht')
  const gradeFor = (recipeId) => recipes.find(r => r.id === recipeId)?.health_grade

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center justify-between mt-4 mb-4">
        <h1 className="text-2xl font-bold text-gray-900">Maaltijdplanner</h1>
      </div>

      <div className="flex items-center justify-between mb-4">
        <button onClick={() => setWeekDate(d => addWeeks(d, -1))} className="p-2 rounded-lg hover:bg-gray-100">
          <ChevronLeft size={20} />
        </button>
        <span className="text-sm font-medium text-gray-700">{formatWeek()}</span>
        <button onClick={() => setWeekDate(d => addWeeks(d, 1))} className="p-2 rounded-lg hover:bg-gray-100">
          <ChevronRight size={20} />
        </button>
      </div>

      <div className="flex gap-2 mb-4 flex-wrap">
        <label className="flex items-center gap-2 text-sm cursor-pointer">
          <input type="checkbox" checked={vegOnly} onChange={e => setVegOnly(e.target.checked)} className="accent-green-600" />
          Alleen vegetarisch
        </label>
      </div>

      <div className="flex gap-2 mb-6 flex-wrap">
        <button
          onClick={suggest}
          disabled={suggestBusy}
          className="flex items-center gap-2 bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-700 disabled:opacity-50 transition"
        >
          <Sparkles size={14} /> Suggesties
        </button>
        {suggestions && (
          <>
            <button
              onClick={reroll}
              disabled={suggestBusy}
              className="flex items-center gap-2 border border-green-600 text-green-700 px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-50 disabled:opacity-50 transition"
            >
              <RefreshCw size={14} className={suggestBusy ? 'animate-spin' : ''} /> Andere suggesties
            </button>
            <button
              onClick={applyAllSuggestions}
              className="flex items-center gap-2 border border-green-600 text-green-700 px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-50 transition"
            >
              Alles toepassen
            </button>
          </>
        )}
        <Link
          to="/voorkeuren"
          className="flex items-center gap-2 border border-gray-200 px-3 py-2 rounded-lg text-sm text-gray-600 hover:bg-gray-50 transition ml-auto"
        >
          <Heart size={14} /> Voorkeuren
        </Link>
        <Link
          to="/importeren/planning"
          className="flex items-center gap-2 border border-gray-200 px-3 py-2 rounded-lg text-sm text-gray-600 hover:bg-gray-50 transition"
        >
          <Upload size={14} /> Importeren
        </Link>
        <Link
          to="/vriezer"
          className="flex items-center gap-2 border border-gray-200 px-3 py-2 rounded-lg text-sm text-gray-600 hover:bg-gray-50 transition"
        >
          <Snowflake size={14} /> Vriezer
        </Link>
        <button
          onClick={loadGrocery}
          className="flex items-center gap-2 border border-gray-200 px-3 py-2 rounded-lg text-sm text-gray-600 hover:bg-gray-50 transition"
        >
          <ShoppingCart size={14} /> Boodschappen
        </button>
      </div>

      {loading ? (
        <div className="text-center py-8 text-gray-400">Laden...</div>
      ) : (
        <div className="space-y-2">
          {DAYS.map(day => {
            const iso = dayISO(weekDate, day)
            const isPast = iso < toISO(new Date())
            const suggestion = suggestions?.[day]
            return (
              <div key={day} className={`bg-white border border-gray-100 rounded-xl p-3 shadow-sm ${isPast ? 'opacity-50' : ''}`}>
                <div className="flex items-baseline justify-between mb-1">
                  <span className="text-xs font-semibold text-gray-500 uppercase tracking-wide">{DAY_LABELS[day]}</span>
                  <span className="text-xs text-gray-400">
                    {new Date(`${iso}T12:00:00`).toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' })}
                  </span>
                </div>
                <div className="divide-y divide-gray-50">
                  {SLOTS.map(slot => (
                    <SlotRow
                      key={slot}
                      day={day}
                      slot={slot}
                      entry={slotEntry(day, slot)}
                      isPast={isPast}
                      suggestion={slot === 'diner' ? suggestion : null}
                      recipeName={(id) => recipes.find(r => r.id === id)?.name}
                      grade={gradeFor}
                      onPick={(mode) => { setPicker({ day, slot, mode }); setSearch('') }}
                      onLock={() => toggleLock(day, slot)}
                      onClear={() => clearSlot(day, slot)}
                      onPortion={(who, v) => changePortion(day, slot, who, v)}
                      onApplySuggestion={() => applySuggestion(day)}
                      onRerollDay={() => rerollDay(day)}
                      onRemoveSide={(rid) => removeSide(day, slot, rid)}
                      onFreezerEaten={(entry) => setFreezerConsumeTarget({
                        day, slot, freezerItemId: entry.freezer_item_id,
                        portions: String(entry.freezer.portions_remaining),
                      })}
                    />
                  ))}
                </div>
              </div>
            )
          })}
        </div>
      )}

      {picker && (
        <div className="fixed inset-0 bg-black/40 z-50 flex items-end">
          <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4 max-h-[70vh] flex flex-col">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-semibold text-gray-900">
                {pickerTitle(picker)} — {DAY_LABELS[picker.day]}
              </h3>
              <button onClick={() => setPicker(null)}><X size={20} className="text-gray-500" /></button>
            </div>
            <input
              value={search}
              onChange={e => setSearch(e.target.value)}
              placeholder="Zoeken..."
              className="border border-gray-200 rounded-lg px-3 py-2 text-sm mb-3 focus:outline-none focus:ring-2 focus:ring-green-500"
              autoFocus
            />
            <div className="overflow-y-auto flex-1 space-y-2">
              {pickerRecipes.map(r => (
                <button
                  key={r.id}
                  onClick={() => selectPickerRecipe(r)}
                  className="w-full flex items-center gap-3 p-2 rounded-lg hover:bg-gray-50 text-left"
                >
                  {r.cover_photo
                    ? <img src={r.cover_photo} alt="" className="w-10 h-10 rounded-lg object-cover shrink-0" />
                    : <div className="w-10 h-10 rounded-lg bg-gray-100 flex items-center justify-center shrink-0">
                        <ChefHat size={16} className="text-gray-300" />
                      </div>
                  }
                  <div>
                    <div className="text-sm font-medium text-gray-900">{r.name}</div>
                    {r.avg_rating && <div className="text-xs text-amber-500">★ {r.avg_rating.toFixed(1)}</div>}
                  </div>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      {freezerConsumeTarget && (
        <div className="fixed inset-0 bg-black/40 z-[60] flex items-end">
          <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-semibold text-gray-900">Uit de vriezer gegeten</h3>
              <button onClick={() => setFreezerConsumeTarget(null)}><X size={20} className="text-gray-500" /></button>
            </div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Aantal porties</label>
            <input
              type="number" min="1"
              value={freezerConsumeTarget.portions}
              onChange={e => setFreezerConsumeTarget(c => ({ ...c, portions: e.target.value }))}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm mb-3 focus:outline-none focus:ring-2 focus:ring-sky-500"
              autoFocus
            />
            <button
              onClick={submitFreezerConsume}
              disabled={!freezerConsumeTarget.portions}
              className="w-full bg-sky-600 text-white py-2.5 rounded-xl text-sm font-medium hover:bg-sky-700 disabled:opacity-50 transition"
            >
              Bevestigen
            </button>
          </div>
        </div>
      )}

      {grocery && (
        <div className="fixed inset-0 bg-black/40 z-50 flex items-end">
          <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4 max-h-[80vh] flex flex-col">
            <div className="flex items-center justify-between mb-4">
              <h3 className="font-semibold text-gray-900">Boodschappenlijst</h3>
              <div className="flex gap-2">
                <button
                  onClick={copyGrocery}
                  className="text-sm text-green-600 font-medium"
                >
                  Kopieer
                </button>
                <button
                  onClick={shareGrocery}
                  className="text-sm text-green-600 font-medium"
                >
                  Deel
                </button>
                <button onClick={() => setGrocery(null)}><X size={20} className="text-gray-500" /></button>
              </div>
            </div>
            {shareStatus && (
              <div className="bg-green-50 border border-green-200 text-green-700 text-xs rounded-lg p-2 mb-3">
                {shareStatus}
              </div>
            )}
            <div className="overflow-y-auto flex-1">
              {grocery.items.length === 0 ? (
                <p className="text-sm text-gray-500">Geen boodschappen voor de rest van deze week.</p>
              ) : (
                <ul className="space-y-2">
                  {grocery.items.map(item => (
                    <li key={item.name} className="flex items-start gap-2 text-sm text-gray-700">
                      <span className="w-1.5 h-1.5 rounded-full bg-green-400 shrink-0 mt-1.5" />
                      <div>
                        <div>
                          {item.quantity && <span className="font-medium">{item.quantity} </span>}
                          <span>{item.name}</span>
                        </div>
                        <div className="text-xs text-gray-400">{item.recipes.join(', ')}</div>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}

      <PlanConflictDialog
        conflict={planConflict}
        onClose={() => { setPlanConflict(null); refetchWeek() }}
      />
    </div>
  )
}

function PortionInput({ label, value, onCommit, disabled }) {
  const [text, setText] = useState(fmtPortion(value))
  useEffect(() => { setText(fmtPortion(value)) }, [value])
  return (
    <label className="flex items-center gap-1 text-xs text-gray-500">
      {label}
      <input
        aria-label={`Porties ${label === 'M' ? 'Michael' : 'Rachel'}`}
        type="text"
        inputMode="decimal"
        value={text}
        disabled={disabled}
        onChange={e => setText(e.target.value)}
        onBlur={() => onCommit(text)}
        onKeyDown={e => { if (e.key === 'Enter') e.currentTarget.blur() }}
        className="w-11 border border-gray-200 rounded px-1 py-0.5 text-xs text-gray-800 text-center disabled:bg-transparent disabled:border-transparent"
      />
    </label>
  )
}

function SlotRow({
  day, slot, entry, isPast, suggestion, recipeName, grade,
  onPick, onLock, onClear, onPortion, onApplySuggestion, onRerollDay, onRemoveSide, onFreezerEaten,
}) {
  const recipeId = entry?.recipe_id
  const name = recipeId ? recipeName(recipeId) || entry?.recipe_name || '...' : null
  const isDinner = slot === 'diner'
  return (
    <div className="py-1.5" data-testid={`slot-${day}-${slot}`}>
      <div className="flex items-center gap-2">
        <span className="text-[11px] font-medium text-gray-400 w-14 shrink-0">{SLOT_LABELS[slot]}</span>
        {name ? (
          <>
            <Link to={`/recipes/${recipeId}`} className="text-sm font-medium text-gray-900 hover:text-green-600 flex-1 min-w-0 truncate">
              {name}
            </Link>
            <HealthBadge grade={grade(recipeId)} />
            {Boolean(entry?.locked) && <Lock size={12} className="text-green-600" />}
            {!isPast && (
              <>
                <button onClick={onLock} className="p-1 text-gray-400 hover:text-gray-600" title={entry?.locked ? 'Losmaken' : 'Vastzetten'}>
                  {entry?.locked ? <Lock size={12} /> : <Unlock size={12} />}
                </button>
                <button onClick={onClear} className="p-1 text-gray-400 hover:text-red-500" title="Leegmaken">
                  <X size={12} />
                </button>
              </>
            )}
          </>
        ) : isPast ? (
          isDinner ? (
            <button
              onClick={() => onPick('log')}
              className="flex items-center gap-1.5 text-sm text-gray-400 hover:text-green-600 transition"
            >
              <CalendarPlus size={13} /> Achteraf toevoegen
            </button>
          ) : <span className="text-sm text-gray-300">–</span>
        ) : (
          <div className="flex items-center gap-2 flex-wrap flex-1">
            <button onClick={() => onPick('main')} className="text-sm text-gray-400 hover:text-green-600 transition">
              {isDinner ? '+ Kies gerecht' : '+ Kies'}
            </button>
            {suggestion && !entry?.locked && (
              <button
                onClick={onApplySuggestion}
                className={
                  suggestion.from_freezer
                    ? 'flex items-center gap-1 text-xs text-sky-600 bg-sky-50 px-2 py-0.5 rounded-full hover:bg-sky-100 transition'
                    : 'flex items-center gap-1 text-xs text-green-600 bg-green-50 px-2 py-0.5 rounded-full hover:bg-green-100 transition'
                }
              >
                {suggestion.from_freezer ? '❄️' : '✨'} {suggestion.name}
                {suggestion.health_grade && <HealthBadge grade={suggestion.health_grade} />}
              </button>
            )}
            {suggestion && !suggestion.from_freezer && !entry?.locked && (
              <button onClick={onRerollDay} title="Andere suggestie voor deze dag" className="p-1 text-gray-300 hover:text-green-600 transition">
                <RefreshCw size={12} />
              </button>
            )}
          </div>
        )}
      </div>

      {name && (
        <div className="flex items-center gap-3 mt-1 ml-16">
          <PortionInput label="M" value={entry?.portions_michael} disabled={isPast} onCommit={v => onPortion('michael', v)} />
          <PortionInput label="R" value={entry?.portions_rachel} disabled={isPast} onCommit={v => onPortion('rachel', v)} />
          <span className="text-[11px] text-gray-300">porties</span>
        </div>
      )}

      {entry?.freezer_item_id && entry?.freezer && (
        <div className="flex items-center gap-2 mt-1.5 ml-16">
          <span className="flex items-center gap-1 text-xs text-sky-600 bg-sky-50 px-2 py-0.5 rounded-full">
            <Snowflake size={10} /> Uit de vriezer
          </span>
          {!isPast && (
            <button onClick={() => onFreezerEaten(entry)} className="text-xs text-sky-600 hover:text-sky-700 font-medium">
              Gegeten
            </button>
          )}
        </div>
      )}

      {isDinner && (entry?.sides?.length > 0 || !isPast) && (
        <div className="flex items-center gap-1.5 flex-wrap mt-1.5 ml-16">
          {entry?.sides?.map(side => (
            <span key={side.recipe_id} className="flex items-center gap-1 text-xs text-gray-600 bg-gray-100 px-2 py-0.5 rounded-full">
              {side.recipe_name}
              {!isPast && (
                <button onClick={() => onRemoveSide(side.recipe_id)} className="text-gray-400 hover:text-red-500">
                  <X size={10} />
                </button>
              )}
            </span>
          ))}
          {!isPast && (
            <button onClick={() => onPick('side')} className="text-xs text-gray-400 hover:text-green-600 transition">
              + Bijgerecht
            </button>
          )}
        </div>
      )}
    </div>
  )
}
