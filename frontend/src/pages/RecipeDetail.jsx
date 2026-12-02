import { useEffect, useState, useCallback } from 'react'
import { useParams, useNavigate, Link } from 'react-router-dom'
import { api } from '../lib/api'
import { getUser } from '../lib/user'
import { StarRating } from '../components/StarRating'
import { Badge } from '../components/Badge'
import { HealthBadge, HealthScale } from '../components/HealthBadge'
import { PlanConflictDialog } from '../components/PlanConflictDialog'
import { RecipePrintSheet } from '../components/RecipePrintSheet'
import { StepText } from '../components/StepText'
import { recipeTimeEstimate } from '../lib/recipeTime'
import {
  Clock, ChefHat, Pencil, Trash2, Play, X, Users, Search, ChevronDown, Leaf, Loader2, CalendarPlus, Printer
} from 'lucide-react'

const todayISO = () => new Date().toLocaleDateString('sv-SE') // YYYY-MM-DD, local

const DIFF_LABELS = { easy: 'Makkelijk', medium: 'Gemiddeld', hard: 'Moeilijk' }

export function RecipeDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [recipe, setRecipe] = useState(null)
  const [sessions, setSessions] = useState([])
  const [loading, setLoading] = useState(true)
  const [editingRatingKey, setEditingRatingKey] = useState(null) // `${sessionId}:${user}`
  const [editingStars, setEditingStars] = useState(0)
  const [showPairPicker, setShowPairPicker] = useState(false)
  const [pairSearch, setPairSearch] = useState('')
  const [pairCandidates, setPairCandidates] = useState([])
  const [pairError, setPairError] = useState('')
  const [showHealth, setShowHealth] = useState(false)
  const [healthReviewing, setHealthReviewing] = useState(false)
  const [healthError, setHealthError] = useState('')
  const [showLogMeal, setShowLogMeal] = useState(false)
  const [logDate, setLogDate] = useState(todayISO)
  const [logBy, setLogBy] = useState(null)
  const [logging, setLogging] = useState(false)
  const [logError, setLogError] = useState('')
  const [planConflict, setPlanConflict] = useState(null)
  const [printing, setPrinting] = useState(false)
  const [browserPrinting, setBrowserPrinting] = useState(false)
  const [printMsg, setPrintMsg] = useState(null) // { ok: bool, text }
  const me = getUser()

  const load = useCallback(() => Promise.all([
    api.getRecipe(id).then(setRecipe),
    api.getSessions(id).then(setSessions),
  ]).finally(() => setLoading(false)), [id])

  useEffect(() => { load() }, [load])

  // The print sheet is only mounted while printing; once it's in the DOM,
  // open the browser dialog. The browser uses document.title as the print
  // header / PDF filename.
  useEffect(() => {
    if (!browserPrinting) return
    const prevTitle = document.title
    const done = () => { document.title = prevTitle; setBrowserPrinting(false) }
    window.addEventListener('afterprint', done, { once: true })
    document.title = recipe.name
    window.print()
    return () => window.removeEventListener('afterprint', done)
  }, [browserPrinting, recipe])

  async function startCooking() {
    const session = await api.createSession({ recipe_id: Number(id), cooked_by: me, cooking_mode: true })
    navigate(`/recipes/${id}/cook?session=${session.id}`)
  }

  async function openPairPicker() {
    setPairError('')
    setPairSearch('')
    setShowPairPicker(true)
    if (pairCandidates.length === 0) {
      const all = await api.getRecipes()
      setPairCandidates(all.filter(r =>
        r.id !== Number(id) && (r.steps || []).some(s => s.track !== 'meanwhile')
      ))
    }
  }

  async function startCookingWithPair(otherRecipe) {
    setPairError('')
    try {
      const group = await api.createSessionGroup([Number(id), otherRecipe.id], me)
      const mySession = group.sessions.find(s => s.recipe_id === Number(id)) || group.sessions[0]
      navigate(`/recipes/${id}/cook?session=${mySession.id}`)
    } catch (e) {
      setPairError(e.message)
    }
  }

  function startEditRating(sessionId, rating) {
    setEditingRatingKey(`${sessionId}:${rating.user}`)
    setEditingStars(rating.stars)
  }

  function cancelEditRating() {
    setEditingRatingKey(null)
  }

  async function saveEditRating(sessionId, user) {
    await api.rateSession(sessionId, { user, stars: editingStars })
    setEditingRatingKey(null)
    await load()
  }

  async function removeRating(sessionId, user) {
    if (!confirm('Beoordeling verwijderen?')) return
    await api.deleteRating(sessionId, user)
    await load()
  }

  async function removePhoto(sessionId, photoId) {
    if (!confirm('Foto verwijderen?')) return
    await api.deletePhoto(sessionId, photoId)
    await load()
  }

  async function deleteRecipe() {
    if (!confirm(`"${recipe.name}" verwijderen?`)) return
    await api.deleteRecipe(id)
    navigate('/recipes')
  }

  function openLogMeal() {
    setLogDate(todayISO())
    setLogBy(me)
    setLogError('')
    setShowLogMeal(true)
  }

  async function submitLogMeal() {
    setLogging(true)
    setLogError('')
    try {
      const res = await api.logMeal({ recipe_id: Number(id), cooked_at: logDate, cooked_by: logBy || me })
      setShowLogMeal(false)
      if (res.plan_conflict) setPlanConflict(res.plan_conflict)
      await load()
    } catch (e) {
      setLogError(e.message)
    } finally {
      setLogging(false)
    }
  }

  // One tap: if the Pi has a printer set up it prints directly (no dialog),
  // otherwise fall back to the browser's print dialog.
  async function printRecipe() {
    setPrintMsg(null)
    setPrinting(true)
    try {
      const status = await api.getPrintStatus().catch(() => ({ enabled: false }))
      if (!status.enabled) {
        setBrowserPrinting(true)
        return
      }
      await api.printRecipe(id)
      setPrintMsg({ ok: true, text: 'Naar de printer gestuurd. Staat hij uit, dan wordt het geprint zodra hij aangaat.' })
    } catch (e) {
      setPrintMsg({ ok: false, text: e.message })
    } finally {
      setPrinting(false)
    }
  }

  async function runHealthReview() {
    setHealthReviewing(true)
    setHealthError('')
    try {
      setRecipe(await api.healthReview(id))
    } catch (e) {
      setHealthError(e.message)
    } finally {
      setHealthReviewing(false)
    }
  }

  if (loading) return <div className="p-6 text-center text-gray-400">Laden...</div>
  if (!recipe) return <div className="p-6 text-center text-gray-400">Niet gevonden.</div>

  const latestSession = sessions[0]
  const timeEst = recipeTimeEstimate(recipe)
  const mainSteps = (recipe.steps || []).filter(s => s.track !== 'meanwhile')
  const meanwhileSteps = (recipe.steps || []).filter(s => s.track === 'meanwhile')
  const filteredPairCandidates = pairCandidates.filter(r =>
    r.name.toLowerCase().includes(pairSearch.toLowerCase())
  )

  return (
    <div className="w-full pb-24 max-w-lg mx-auto">
      {recipe.cover_photo ? (
        <div className="relative h-56 bg-gray-100">
          <img src={recipe.cover_photo} alt={recipe.name} className="w-full h-full object-cover" />
          <div className="absolute inset-0 bg-gradient-to-t from-black/50 to-transparent" />
        </div>
      ) : (
        <div className="h-32 bg-gradient-to-br from-green-50 to-emerald-100 flex items-center justify-center">
          <ChefHat size={48} className="text-green-300" />
        </div>
      )}

      <div className="p-4">
        <div className="flex items-start justify-between gap-3 mb-3">
          <h1 className="text-2xl font-bold text-gray-900">{recipe.name}</h1>
          <div className="flex gap-2 shrink-0">
            <button onClick={printRecipe} disabled={printing} aria-label="Afdrukken" className="p-2 rounded-lg bg-gray-100 hover:bg-gray-200 disabled:opacity-50 transition">
              {printing
                ? <Loader2 size={16} className="text-gray-600 animate-spin" />
                : <Printer size={16} className="text-gray-600" />}
            </button>
            <Link to={`/recipes/${id}/edit`} className="p-2 rounded-lg bg-gray-100 hover:bg-gray-200 transition">
              <Pencil size={16} className="text-gray-600" />
            </Link>
            <button onClick={deleteRecipe} className="p-2 rounded-lg bg-gray-100 hover:bg-red-100 transition">
              <Trash2 size={16} className="text-gray-500 hover:text-red-500" />
            </button>
          </div>
        </div>

        {printMsg && (
          <div className={`text-xs rounded-lg p-2 mb-3 border flex items-center justify-between gap-2 ${
            printMsg.ok ? 'bg-green-50 border-green-200 text-green-700' : 'bg-red-50 border-red-200 text-red-700'
          }`}>
            <span>{printMsg.text}</span>
            {printMsg.ok
              ? <button onClick={() => setPrintMsg(null)} aria-label="Sluiten"><X size={14} /></button>
              : <button onClick={() => { setPrintMsg(null); setBrowserPrinting(true) }} className="font-medium underline shrink-0">
                  Via browser afdrukken
                </button>}
          </div>
        )}

        <div className="flex flex-wrap gap-2 mb-4">
          {recipe.is_vegan && <Badge color="emerald">Vegan</Badge>}
          {!recipe.is_vegan && recipe.is_vegetarian && <Badge color="green">Vegetarisch</Badge>}
          {recipe.cuisine_type && <Badge>{recipe.cuisine_type}</Badge>}
          {recipe.difficulty && <Badge color="amber">{DIFF_LABELS[recipe.difficulty]}</Badge>}
          {timeEst && (
            <Badge color="blue">
              <span className="flex items-center gap-1">
                <Clock size={10} /> {timeEst.measured ? '~' : ''}{timeEst.minutes} min{recipe.prep_time ? ` · ${recipe.prep_time} min actief` : ''}
              </span>
            </Badge>
          )}
        </div>

        {timeEst?.measured && (
          <p className="text-xs text-gray-400 mb-4">
            Gemiddelde van jullie kooksessies{recipe.cook_time ? ` · recept: ${recipe.cook_time} min` : ''}
          </p>
        )}

        {recipe.avg_rating && (
          <div className="flex items-center gap-2 mb-1">
            <StarRating value={recipe.avg_rating} readonly size={5} />
            <span className="text-sm text-gray-500">{recipe.avg_rating.toFixed(1)}</span>
          </div>
        )}
        {recipe.avg_rating && (
          <p className="text-xs text-gray-500 mb-4" data-testid="rating-per-person">
            {['michael', 'rachel'].map(u => {
              const stars = sessions.flatMap(s => s.ratings).filter(r => r.user === u).map(r => r.stars)
              const avg = stars.length ? (stars.reduce((a, b) => a + b, 0) / stars.length).toFixed(1).replace('.', ',') : '–'
              return `${u === 'michael' ? 'Michael' : 'Rachel'}: ${avg}`
            }).join(' · ')}
          </p>
        )}

        {(recipe.kcal_per_portion != null || recipe.protein_per_portion != null || recipe.tags?.length > 0 || recipe.source_url) && (
          <div className="mb-4 space-y-2">
            {(recipe.kcal_per_portion != null || recipe.protein_per_portion != null) && (
              <p className="text-sm text-gray-700">
                Per portie:{' '}
                {recipe.kcal_per_portion != null && <span>{Math.round(recipe.kcal_per_portion)} kcal</span>}
                {recipe.kcal_per_portion != null && recipe.protein_per_portion != null && ' · '}
                {recipe.protein_per_portion != null && <span>{String(recipe.protein_per_portion).replace('.', ',')} g eiwit</span>}
              </p>
            )}
            {recipe.tags?.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {recipe.tags.map(t => (
                  <span key={t} className="text-xs bg-green-50 text-green-700 px-2 py-0.5 rounded-full">{t}</span>
                ))}
              </div>
            )}
            {recipe.source_url && (
              <a href={recipe.source_url} target="_blank" rel="noreferrer" className="text-xs text-gray-500 underline break-all">
                Bron: {recipe.source_url}
              </a>
            )}
          </div>
        )}

        {!recipe.is_advent && <div className="mb-4">
          <button
            onClick={() => setShowHealth(v => !v)}
            className="flex items-center gap-2 text-sm text-gray-700"
          >
            {recipe.health_grade
              ? <HealthBadge grade={recipe.health_grade} size="md" />
              : <Leaf size={18} className="text-gray-300" />}
            <span className="font-medium">
              Gezondheid{recipe.health_score != null ? ` · ${recipe.health_score}/100` : ' · nog niet beoordeeld'}
            </span>
            <ChevronDown size={14} className={`text-gray-400 transition ${showHealth ? 'rotate-180' : ''}`} />
          </button>

          {showHealth && (
            <div className="mt-2 bg-gray-50 rounded-xl p-3 text-sm">
              <div className="mb-3">
                <HealthScale grade={recipe.health_grade} />
              </div>
              {recipe.health_rationale
                ? <p className="text-gray-600">{recipe.health_rationale}</p>
                : <p className="text-gray-400 italic">Nog geen beoordeling. Laat de AI dit recept beoordelen.</p>}
              {recipe.health_tip && (
                <p className="mt-2 text-green-700"><span className="font-semibold">Tip:</span> {recipe.health_tip}</p>
              )}
              {healthError && <p className="mt-2 text-red-600">{healthError}</p>}
              <div className="mt-3 flex items-center gap-3">
                <button
                  onClick={runHealthReview}
                  disabled={healthReviewing}
                  className="flex items-center gap-1.5 border border-green-600 text-green-700 px-3 py-1.5 rounded-lg text-sm font-medium hover:bg-green-50 disabled:opacity-50 transition"
                >
                  {healthReviewing ? <Loader2 size={14} className="animate-spin" /> : <Leaf size={14} />}
                  {recipe.health_score != null ? 'Opnieuw beoordelen' : 'Gezondheid beoordelen'}
                </button>
                {recipe.health_scored_at && (
                  <span className="text-xs text-gray-400">
                    {new Date(recipe.health_scored_at).toLocaleDateString('nl-NL', { day: 'numeric', month: 'short', year: 'numeric' })}
                  </span>
                )}
              </div>
            </div>
          )}
        </div>}

        {recipe.description && (
          <p className="text-gray-600 text-sm mb-6">{recipe.description}</p>
        )}

        {recipe.ingredients?.length > 0 && (
          <section className="mb-6">
            <h2 className="text-base font-semibold text-gray-900 mb-3">Ingrediënten</h2>
            <ul className="space-y-1.5">
              {recipe.ingredients.map(ing => (
                <li key={ing.id} className="flex items-center gap-2 text-sm">
                  <span className="w-1.5 h-1.5 rounded-full bg-green-500 shrink-0" />
                  {ing.amount && <span className="font-medium text-gray-700">{ing.amount} {ing.unit}</span>}
                  <span className="text-gray-600">{ing.name}</span>
                </li>
              ))}
            </ul>
          </section>
        )}

        {mainSteps.length > 0 && (
          <section className="mb-6">
            <h2 className="text-base font-semibold text-gray-900 mb-3">Bereiding</h2>
            <ol className="space-y-3">
              {mainSteps.map((step, i) => (
                <li key={i} className="flex gap-3">
                  <span className="shrink-0 w-6 h-6 rounded-full bg-green-100 text-green-700 text-xs font-bold flex items-center justify-center mt-0.5">
                    {i + 1}
                  </span>
                  <div className="text-sm text-gray-700">
                    <StepText text={step.description} ingredients={recipe.ingredients} />
                    {step.wait_time_minutes && (
                      <span className="ml-2 text-xs text-amber-600">({step.wait_time_minutes} min wachten)</span>
                    )}
                  </div>
                </li>
              ))}
            </ol>
          </section>
        )}

        {meanwhileSteps.length > 0 && (
          <section className="mb-6">
            <h2 className="text-base font-semibold text-gray-900 mb-3">Ondertussen</h2>
            <ul className="space-y-2">
              {meanwhileSteps.map((step, i) => (
                <li key={i} className="flex gap-2 items-start text-sm text-gray-700">
                  <span className="shrink-0 mt-1.5 w-1.5 h-1.5 rounded-full bg-sky-400" />
                  <StepText text={step.description} ingredients={recipe.ingredients} />
                </li>
              ))}
            </ul>
          </section>
        )}

        <div className="border-t border-gray-100 pt-6">
          <div className="flex items-center justify-between mb-2 gap-2">
            <h2 className="text-base font-semibold text-gray-900">Kooksessies</h2>
            <div className="flex gap-2">
              <button
                onClick={openPairPicker}
                disabled={!mainSteps.length}
                className="flex items-center gap-1.5 border border-gray-200 text-gray-600 px-3 py-2 rounded-lg text-sm font-medium hover:bg-gray-50 disabled:opacity-50 transition"
              >
                <Users size={14} /> Kook samen met...
              </button>
              <button
                onClick={startCooking}
                disabled={!mainSteps.length}
                className="flex items-center gap-1.5 bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-700 disabled:opacity-50 transition"
              >
                <Play size={14} /> Start koken
              </button>
            </div>
          </div>
          <button
            onClick={openLogMeal}
            className="flex items-center gap-1.5 text-sm text-gray-500 hover:text-green-600 transition mb-4"
          >
            <CalendarPlus size={14} /> Al gekookt (achteraf toevoegen)
          </button>

          {sessions.map(s => (
            <div key={s.id} className="border border-gray-100 rounded-xl p-3 mb-3 bg-white">
              <div className="text-xs text-gray-400 mb-2">
                {new Date(s.cooked_at).toLocaleDateString('nl-NL', { day: 'numeric', month: 'long', year: 'numeric' })}
              </div>
              {s.ratings.map(r => {
                const key = `${s.id}:${r.user}`
                const isEditing = editingRatingKey === key
                return (
                  <div key={r.id} className="flex items-center gap-2 mb-1">
                    <span className="text-xs text-gray-500 w-14 capitalize">{r.user}</span>
                    {isEditing ? (
                      <>
                        <StarRating value={editingStars} onChange={setEditingStars} size={4} />
                        <button onClick={() => saveEditRating(s.id, r.user)} className="text-xs text-green-600 font-medium">
                          Opslaan
                        </button>
                        <button onClick={cancelEditRating} className="text-xs text-gray-400 hover:text-gray-600">
                          Annuleren
                        </button>
                      </>
                    ) : (
                      <>
                        <StarRating value={r.stars} readonly size={4} />
                        {r.user === me && (
                          <div className="flex items-center gap-1 ml-auto">
                            <button onClick={() => startEditRating(s.id, r)} className="text-gray-400 hover:text-gray-600">
                              <Pencil size={12} />
                            </button>
                            <button onClick={() => removeRating(s.id, r.user)} className="text-gray-400 hover:text-red-500">
                              <Trash2 size={12} />
                            </button>
                          </div>
                        )}
                      </>
                    )}
                  </div>
                )
              })}
              {s.photos.length > 0 && (
                <div className="flex gap-2 mt-2 flex-wrap">
                  {s.photos.map(photo => (
                    <div key={photo.id} className="relative">
                      <img src={photo.file_path} alt="" className="h-16 w-16 rounded-lg object-cover" />
                      {photo.uploaded_by === me && (
                        <button
                          onClick={() => removePhoto(s.id, photo.id)}
                          className="absolute -top-1.5 -right-1.5 bg-white rounded-full p-0.5 shadow text-gray-400 hover:text-red-500"
                        >
                          <X size={12} />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              )}
              {s.notes && <p className="text-xs text-gray-500 mt-2">{s.notes}</p>}
            </div>
          ))}
        </div>
      </div>

      {showPairPicker && (
        <div className="fixed inset-0 bg-black/40 z-[60] flex items-end">
          <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4 max-h-[70vh] flex flex-col">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-semibold text-gray-900">Kook samen met...</h3>
              <button onClick={() => setShowPairPicker(false)}><X size={20} className="text-gray-500" /></button>
            </div>
            {pairError && (
              <div className="bg-red-50 border border-red-200 text-red-700 text-xs rounded-lg p-2 mb-3">{pairError}</div>
            )}
            <div className="relative mb-3">
              <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
              <input
                value={pairSearch}
                onChange={e => setPairSearch(e.target.value)}
                placeholder="Zoek recept..."
                className="w-full pl-9 pr-3 py-2 border border-gray-200 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-green-500"
                autoFocus
              />
            </div>
            <div className="overflow-y-auto flex-1 space-y-2">
              {filteredPairCandidates.length === 0 && (
                <p className="text-sm text-gray-400 text-center py-6">Geen andere recepten gevonden.</p>
              )}
              {filteredPairCandidates.map(r => (
                <button
                  key={r.id}
                  onClick={() => startCookingWithPair(r)}
                  className="w-full flex items-center gap-3 p-2 rounded-lg hover:bg-gray-50 text-left"
                >
                  {r.cover_photo
                    ? <img src={r.cover_photo} alt="" className="w-10 h-10 rounded-lg object-cover shrink-0" />
                    : <div className="w-10 h-10 rounded-lg bg-gray-100 flex items-center justify-center shrink-0">
                        <ChefHat size={16} className="text-gray-300" />
                      </div>
                  }
                  <div className="text-sm font-medium text-gray-900">{r.name}</div>
                </button>
              ))}
            </div>
          </div>
        </div>
      )}

      {showLogMeal && (
        <div className="fixed inset-0 bg-black/40 z-[60] flex items-end">
          <div className="bg-white w-full max-w-lg mx-auto rounded-t-2xl p-4">
            <div className="flex items-center justify-between mb-3">
              <h3 className="font-semibold text-gray-900">Al gekookt — {recipe.name}</h3>
              <button onClick={() => setShowLogMeal(false)}><X size={20} className="text-gray-500" /></button>
            </div>
            {logError && (
              <div className="bg-red-50 border border-red-200 text-red-700 text-xs rounded-lg p-2 mb-3">{logError}</div>
            )}
            <label className="block text-sm font-medium text-gray-700 mb-1">Wanneer gegeten?</label>
            <input
              type="date"
              value={logDate}
              max={todayISO()}
              onChange={e => setLogDate(e.target.value)}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm mb-3 focus:outline-none focus:ring-2 focus:ring-green-500"
            />
            <label className="block text-sm font-medium text-gray-700 mb-1">Wie kookte?</label>
            <div className="flex gap-2 mb-4">
              {['michael', 'rachel'].map(u => (
                <button
                  key={u}
                  onClick={() => setLogBy(u)}
                  className={`flex-1 py-2 rounded-lg text-sm font-medium border capitalize transition ${
                    (logBy || me) === u ? 'bg-green-600 text-white border-green-600' : 'bg-white text-gray-600 border-gray-200'
                  }`}
                >
                  {u}
                </button>
              ))}
            </div>
            <button
              onClick={submitLogMeal}
              disabled={logging || !logDate}
              className="w-full bg-green-600 text-white py-2.5 rounded-xl text-sm font-medium hover:bg-green-700 disabled:opacity-50 transition flex items-center justify-center gap-2"
            >
              {logging && <Loader2 size={14} className="animate-spin" />}
              Toevoegen
            </button>
            <p className="text-xs text-gray-400 mt-2">
              Wordt op de planning van die dag gezet en jullie krijgen allebei een beoordeling.
            </p>
          </div>
        </div>
      )}

      <PlanConflictDialog
        conflict={planConflict}
        onClose={() => { setPlanConflict(null); load() }}
      />

      {browserPrinting && <RecipePrintSheet recipe={recipe} timeEst={timeEst} />}
    </div>
  )
}
