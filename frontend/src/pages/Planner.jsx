import { useState, useEffect } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { HealthBadge } from '../components/HealthBadge'
import { PlanConflictDialog } from '../components/PlanConflictDialog'
import { PlannerCookList } from '../components/CookPlan'
import { getUser } from '../lib/user'
import { PersonSheet, SlotDishes, hasDeviation, fmtNum } from '../components/SlotPersons'
import {
  ChevronLeft, ChevronRight, CookingPot, Sparkles, Lock, Unlock, ShoppingCart, X, ChefHat, Snowflake, RefreshCw, CalendarPlus, Heart, Upload, BookOpen, Users
} from 'lucide-react'
import { useEdgeGlow } from '../lib/motion'
import { Switch, SwapIcon } from '../components/motion'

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
  const [searchParams] = useSearchParams()
  // ?datum=JJJJ-MM-DD (from a notification) opens the week of that day.
  const [weekDate, setWeekDate] = useState(() => {
    const d = searchParams.get('datum')
    return getSunday(d && /^\d{4}-\d{2}-\d{2}$/.test(d) ? new Date(`${d}T12:00:00`) : new Date())
  })
  const weekStart = toISO(weekDate)
  const [plan, setPlan] = useState({})
  const [suggestions, setSuggestions] = useState(null)
  const [rejected, setRejected] = useState([]) // recipe ids rejected this suggestion round
  const [suggestBusy, setSuggestBusy] = useState(false)
  useEdgeGlow(suggestBusy)
  const [recipes, setRecipes] = useState([])
  const [picker, setPicker] = useState(null) // { day, slot, mode: 'main' | 'side' | 'log' }
  const [vegOnly, setVegOnly] = useState(false)
  const [loading, setLoading] = useState(true)
  const [search, setSearch] = useState('')
  const [personTarget, setPersonTarget] = useState(null) // { day, slot }
  const [freezerStock, setFreezerStock] = useState(null) // freezer dishes for the picker
  const [planConflict, setPlanConflict] = useState(null)
  const [cookPlan, setCookPlan] = useState([])
  const me = getUser()

  useEffect(() => {
    setLoading(true)
    Promise.all([
      api.getWeek(weekStart).then(setPlan),
      api.getRecipes().then(setRecipes),
    ]).finally(() => setLoading(false))
    setSuggestions(null)
    setRejected([])
    loadCookPlan()
  }, [weekStart])

  function loadCookPlan() {
    const end = new Date(weekDate)
    end.setDate(end.getDate() + 6)
    return api.getCookPlan(weekStart, toISO(end)).then(r => setCookPlan(r.kookmomenten)).catch(() => setCookPlan([]))
  }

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
    if (!entry?.recipe_id && !entry?.freezer_item_id) return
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
    setPicker(null)
    if (hasDeviation(entry)) return refetchWeek()
    setSlotState(day, slot, { ...body, recipe_name: recipe.name, sides: entry?.sides || [] })
  }

  // A freezer stock dish for both (shared), without a stand-in recipe.
  async function pickFreezer(day, slot, item) {
    const entry = slotEntry(day, slot)
    const body = bodyFor(entry, { recipe_id: item.recept_id ?? null, locked: false, freezer_item_id: item.id })
    await api.setSlot(weekStart, day, slot, body)
    setPicker(null)
    await refetchWeek()
  }

  function openFreezerPicker() {
    setPicker(p => ({ ...p, mode: 'freezer' }))
    api.getFreezerStock().then(s => setFreezerStock(s.gerechten || [])).catch(() => setFreezerStock([]))
  }

  async function changePortion(day, slot, who, value) {
    const entry = slotEntry(day, slot)
    const n = Number(String(value).replace(',', '.'))
    if ((!entry?.recipe_id && !entry?.freezer_item_id) || !Number.isFinite(n) || n < 0 || n > 20) return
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
    setSlotState(day, slot, !entry?.recipe_id && !entry?.freezer_item_id && !hasDeviation(entry) && sides.length === 0
      ? null : { ...entry, sides })
  }

  // Eaten now: book what the plan reserved for this meal out of the stock
  // (otherwise that happens automatically after the day).
  async function freezerEaten(day, slot, entry) {
    await api.bookOutFreezerMeal(entry.freezer_item_id, dayISO(weekDate, day), slot)
    await refetchWeek()
  }

  function selectPickerRecipe(r) {
    if (picker.mode === 'side') return addSide(picker.day, picker.slot, r)
    if (picker.mode === 'log') return logMeal(picker.day, r)
    return pickRecipe(picker.day, picker.slot, r)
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
      : !r.is_side_dish && (picker?.slot !== 'diner' && picker?.mode !== 'log' ? true : !r.is_baking && !r.is_advent))
  ).sort((a, b) => {
    const slot = picker?.mode === 'log' ? 'diner' : picker?.slot
    return Number((b.tags || []).includes(slot)) - Number((a.tags || []).includes(slot))
  })

  const PICKER_TITLE = { side: 'Kies bijgerecht', log: 'Wat hebben jullie gegeten?', main: 'Kies gerecht', freezer: 'Uit de vriezer' }
  const pickerTitle = (p) => p.mode === 'main' && p.slot !== 'diner' ? `Kies ${SLOT_LABELS[p.slot].toLowerCase()}` : (PICKER_TITLE[p.mode] || 'Kies gerecht')
  const gradeFor = (recipeId) => recipes.find(r => r.id === recipeId)?.health_grade

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <div className="flex items-center justify-between mt-4 mb-4">
        <h1 className="text-2xl font-bold text-gray-900">Maaltijdplanner</h1>
      </div>

      <div className="grid grid-cols-2 gap-3 mb-4">
        <Link
          to="/recipes"
          className="flex items-center justify-center gap-2 bg-white border-2 border-green-600 text-green-700 py-3 rounded-xl text-sm font-semibold hover:bg-green-50 transition"
        >
          <BookOpen size={18} /> Recepten
        </Link>
        <Link
          to={`/boodschappen?van=${weekStart}&tot=${dayISO(weekDate, 'sat')}`}
          className="flex items-center justify-center gap-2 bg-green-600 text-white py-3 rounded-xl text-sm font-semibold hover:bg-green-700 transition"
        >
          <ShoppingCart size={18} /> Boodschappen
        </Link>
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
          <Switch checked={vegOnly} onChange={e => setVegOnly(e.target.checked)} />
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
      </div>

      {loading ? (
        <div className="text-center py-8 text-gray-400">Laden...</div>
      ) : (
        <div className="space-y-2 stagger">
          {DAYS.map(day => {
            const iso = dayISO(weekDate, day)
            const isPast = iso < toISO(new Date())
            const suggestion = suggestions?.[day]
            const cookItems = cookPlan.filter(c => c.datum === iso)
            return (
              <div key={day} className={`bg-white border border-gray-100 rounded-xl p-3 shadow-sm ${isPast ? 'opacity-50' : ''}`}>
                <div className="flex items-baseline justify-between mb-1">
                  <span className="text-xs font-semibold text-gray-500 uppercase tracking-wide flex items-center gap-1">
                    {DAY_LABELS[day]}
                    {cookItems.length > 0 && <CookingPot size={13} className="text-green-600" aria-label="kookmomenten" data-testid={`cookpot-${iso}`} />}
                  </span>
                  <span className="text-xs text-gray-400">
                    {new Date(`${iso}T12:00:00`).toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' })}
                  </span>
                </div>
                {plan?.[day]?.totalen?.tekst && (
                  <div className="text-[11px] text-gray-400 mb-1" data-testid={`totals-${day}`}>{plan[day].totalen.tekst}</div>
                )}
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
                      onFreezerEaten={(entry) => freezerEaten(day, slot, entry)}
                      onPersons={() => setPersonTarget({ day, slot })}
                    />
                  ))}
                </div>
                <PlannerCookList items={cookItems} onChanged={loadCookPlan} />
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
            {picker.mode === 'main' && (
              <button onClick={openFreezerPicker}
                className="flex items-center gap-1.5 self-start text-xs text-sky-700 bg-sky-50 px-2.5 py-1 rounded-full mb-2">
                <Snowflake size={12} /> Uit de vriezer
              </button>
            )}
            {picker.mode === 'freezer' ? (
              <div className="overflow-y-auto flex-1 space-y-1" data-testid="freezer-picker">
                {freezerStock === null && <p className="text-sm text-gray-400">Laden...</p>}
                {freezerStock?.length === 0 && <p className="text-sm text-gray-400">Geen gerechten in de vriezer.</p>}
                {(freezerStock || []).map(i => (
                  <button key={i.id} onClick={() => pickFreezer(picker.day, picker.slot, i)}
                    className="w-full flex items-center justify-between gap-3 p-2 rounded-lg hover:bg-sky-50 text-left">
                    <span className="text-sm font-medium text-gray-900 flex items-center gap-1.5">
                      <Snowflake size={12} className="text-sky-500" /> {i.naam}
                    </span>
                    <span className="text-xs text-gray-500">nog {fmtNum(i.vrij)} vrij</span>
                  </button>
                ))}
              </div>
            ) : (<>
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
            </>)}
          </div>
        </div>
      )}

      {personTarget && (
        <PersonSheet
          weekStart={weekStart}
          day={personTarget.day}
          slot={personTarget.slot}
          title={`${DAY_LABELS[personTarget.day].toLowerCase()} ${SLOT_LABELS[personTarget.slot].toLowerCase()}`}
          entry={slotEntry(personTarget.day, personTarget.slot)}
          recipes={recipes}
          onClose={() => setPersonTarget(null)}
          onSaved={async () => { setPersonTarget(null); await refetchWeek() }}
        />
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
  onPick, onLock, onClear, onPortion, onApplySuggestion, onRerollDay, onRemoveSide, onFreezerEaten, onPersons,
}) {
  const recipeId = entry?.recipe_id
  const name = recipeId
    ? recipeName(recipeId) || entry?.recipe_name || '...'
    : (entry?.freezer_item_id ? entry?.naam || entry?.freezer?.name || 'Uit de vriezer' : null)
  const deviation = hasDeviation(entry)
  const isDinner = slot === 'diner'
  return (
    <div className="py-1.5" data-testid={`slot-${day}-${slot}`}>
      <div className="flex items-center gap-2">
        <span className="text-[11px] font-medium text-gray-400 w-14 shrink-0">{SLOT_LABELS[slot]}</span>
        {name ? (
          <>
            {recipeId ? (
              <Link to={`/recipes/${recipeId}`} className="text-sm font-medium text-gray-900 hover:text-green-600 flex-1 min-w-0 truncate">
                {name}
              </Link>
            ) : (
              <span className="text-sm font-medium text-gray-900 flex-1 min-w-0 truncate flex items-center gap-1">
                <Snowflake size={12} className="text-sky-500 shrink-0" /> {name}
              </span>
            )}
            {recipeId && <HealthBadge grade={grade(recipeId)} />}
            {Boolean(entry?.locked) && <Lock size={12} className="text-green-600" />}
            {!isPast && (
              <>
                <button onClick={onPersons} className={`p-1 hover:text-green-600 ${deviation ? 'text-green-600' : 'text-gray-400'}`} title="Per persoon" aria-label="Per persoon">
                  <Users size={12} />
                </button>
                <button onClick={onLock} className="p-1 text-gray-400 hover:text-gray-600" title={entry?.locked ? 'Losmaken' : 'Vastzetten'}>
                  <SwapIcon icon={entry?.locked ? Lock : Unlock} size={12} />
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
            <button onClick={onPersons} className={`p-1 hover:text-green-600 ${deviation ? 'text-green-600' : 'text-gray-300'}`} title="Per persoon" aria-label="Per persoon">
              <Users size={12} />
            </button>
            {deviation && !isPast && (
              <button onClick={onClear} className="p-1 text-gray-400 hover:text-red-500" title="Leegmaken">
                <X size={12} />
              </button>
            )}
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

      <SlotDishes entry={entry} />

      {entry?.freezer_item_id && entry?.freezer && (
        <div className="flex items-center gap-2 mt-1.5 ml-16">
          <span className="flex items-center gap-1 text-xs text-sky-600 bg-sky-50 px-2 py-0.5 rounded-full">
            <Snowflake size={10} /> Uit de vriezer
          </span>
          {entry.freezer.portions_remaining != null && (
            <span className="text-[11px] text-gray-400">nog {fmtNum(entry.freezer.portions_remaining)} in de vriezer</span>
          )}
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
