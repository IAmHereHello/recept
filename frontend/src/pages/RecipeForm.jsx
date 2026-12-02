import { useState, useEffect, useRef } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import { Loader2, Link as LinkIcon, X, ChevronRight, ChevronLeft } from 'lucide-react'
import { StepEditor, stepsFromApi, stepsToApi } from '../components/StepEditor'
import { RecipeImagePicker } from '../components/RecipeImagePicker'
import { normName, renameTag, unknownTags } from '../lib/stepIngredients'

const EMPTY = {
  name: '', description: '', cook_time: '', prep_time: '', difficulty: '',
  cuisine_type: '', is_vegetarian: false, is_vegan: false,
  is_side_dish: false, is_baking: false, is_advent: false,
  portions: '', is_freezable: true, freezer_months: '',
  image_path: null,
  kcal_per_portion: '', protein_per_portion: '', source_url: '', tags: [],
  ingredients: [], steps: [],
}

const STANDARD_TAGS = ['ontbijt', 'lunch', 'diner', 'snack', 'meeneembaar-magnetron', 'meal-prep']

function toNumberOrNull(v) {
  if (v === '' || v == null) return null
  const n = Number(String(v).replace(',', '.'))
  return Number.isFinite(n) ? n : null
}

export function RecipeForm() {
  const { id } = useParams()
  const isEdit = Boolean(id)
  const navigate = useNavigate()
  const [form, setForm] = useState(EMPTY)
  const [loading, setLoading] = useState(isEdit)
  const [saving, setSaving] = useState(false)
  const [scoringHealth, setScoringHealth] = useState(false)
  const [rescoreHealth, setRescoreHealth] = useState(false)
  const [importUrl, setImportUrl] = useState('')
  const [importing, setImporting] = useState(false)
  const [error, setError] = useState('')

  // Ingredient two-phase state
  const [ingredientPhase, setIngredientPhase] = useState('names') // 'names' | 'amounts'
  const [ingredientNamesText, setIngredientNamesText] = useState('')
  const [namesCaret, setNamesCaret] = useState(0)
  const namesRef = useRef(null)

  // Steps as a structured main/meanwhile list (see StepEditor)
  const [editorSteps, setEditorSteps] = useState([])

  // Catalog names (same spelling as the shopping list) for autocomplete.
  const [catalogNames, setCatalogNames] = useState([])
  useEffect(() => {
    Promise.resolve()
      .then(() => api.getCatalog())
      .then(c => setCatalogNames(
        (c?.items || []).slice().sort((a, b) => (b.in_recepten || 0) - (a.in_recepten || 0)).map(i => i.naam),
      ))
      .catch(() => setCatalogNames([]))
  }, [])

  useEffect(() => {
    if (isEdit) {
      api.getRecipe(id).then(r => {
        setForm({
          ...r, cook_time: r.cook_time ?? '', prep_time: r.prep_time ?? '', portions: r.portions ?? '', freezer_months: r.freezer_months ?? '',
          kcal_per_portion: r.kcal_per_portion ?? '', protein_per_portion: r.protein_per_portion ?? '',
          source_url: r.source_url ?? '', tags: r.tags || [],
        })
        setIngredientPhase('amounts')
        setEditorSteps(stepsFromApi(r.steps))
        setLoading(false)
      })
    }
  }, [id])

  function set(key, val) {
    setForm(f => ({ ...f, [key]: val }))
  }

  const [newTag, setNewTag] = useState('')

  function toggleTag(tag) {
    setForm(f => ({
      ...f,
      tags: (f.tags || []).includes(tag) ? f.tags.filter(t => t !== tag) : [...(f.tags || []), tag],
    }))
  }

  function addCustomTag() {
    const tag = newTag.trim().toLowerCase().split(/\s+/).join('-')
    if (tag && !(form.tags || []).includes(tag)) setForm(f => ({ ...f, tags: [...(f.tags || []), tag] }))
    setNewTag('')
  }

  // The line the caret is on in the names textarea, and catalog names for it.
  function currentLine() {
    const t = ingredientNamesText
    const start = t.lastIndexOf('\n', Math.max(0, namesCaret - 1)) + 1
    let end = t.indexOf('\n', namesCaret)
    if (end === -1) end = t.length
    return { start, end, text: t.slice(start, end) }
  }

  function applyNameSuggestion(name) {
    const { start, end } = currentLine()
    const t = ingredientNamesText
    const next = t.slice(0, start) + name + t.slice(end)
    setIngredientNamesText(next)
    const pos = start + name.length
    setNamesCaret(pos)
    requestAnimationFrame(() => {
      namesRef.current?.focus()
      namesRef.current?.setSelectionRange(pos, pos)
    })
  }

  function confirmIngredientNames() {
    const lines = ingredientNamesText.split('\n').map(l => l.trim()).filter(Boolean)
    // Preserve existing amounts when name matches
    const existing = form.ingredients.reduce((map, ing) => {
      map[ing.name.toLowerCase()] = ing
      return map
    }, {})
    // Same line, new spelling: let step tags follow the rename.
    const oldNames = form.ingredients.map(i => i.name)
    const newKeys = new Set(lines.map(normName))
    if (oldNames.length === lines.length) {
      const renames = oldNames
        .map((o, i) => [o, lines[i]])
        .filter(([o, n]) => normName(o) !== normName(n) && !newKeys.has(normName(o)))
      if (renames.length) {
        setEditorSteps(steps => steps.map(s => ({
          ...s,
          description: renames.reduce((d, [o, n]) => renameTag(d, o, n), s.description),
        })))
      }
    }
    setForm(f => ({
      ...f,
      ingredients: lines.map((name, i) => {
        const match = existing[name.toLowerCase()]
        return { name, amount: match?.amount ?? '', unit: match?.unit ?? '', sort_order: i }
      }),
    }))
    setIngredientPhase('amounts')
  }

  function backToIngredientNames() {
    setIngredientNamesText(form.ingredients.map(i => i.name).join('\n'))
    setIngredientPhase('names')
  }

  function updateIngredient(i, key, val) {
    if (key === 'name') {
      const oldName = form.ingredients[i]?.name
      if (oldName && normName(oldName) !== normName(val) && val.trim()) {
        setEditorSteps(steps => steps.map(s => ({ ...s, description: renameTag(s.description, oldName, val) })))
      }
    }
    setForm(f => {
      const next = [...f.ingredients]
      next[i] = { ...next[i], [key]: val }
      return { ...f, ingredients: next }
    })
  }

  // A step tag picked an ingredient that is not in the recipe yet: add it.
  function addIngredientFromStep(name) {
    const key = normName(name)
    if (!key || form.ingredients.some(i => normName(i.name) === key)) return
    if (ingredientPhase === 'names') {
      setIngredientNamesText(t => (t.trim() ? `${t.replace(/\s+$/, '')}\n${name}` : name))
    }
    setForm(f => ({
      ...f,
      ingredients: [...f.ingredients, { name, amount: '', unit: '', sort_order: f.ingredients.length }],
    }))
  }

  function removeIngredient(i) {
    setForm(f => ({ ...f, ingredients: f.ingredients.filter((_, j) => j !== i) }))
  }

  async function doImport() {
    if (!importUrl.trim()) return
    setImporting(true)
    setError('')
    try {
      const data = await api.importUrl(importUrl.trim())
      setForm(f => ({
        ...f,
        ...data,
        cook_time: data.cook_time ?? '',
        prep_time: data.prep_time ?? '',
        ingredients: (data.ingredients || []).map((ing, i) => ({ ...ing, sort_order: i })),
      }))
      setIngredientPhase('amounts')
      setEditorSteps(stepsFromApi(data.steps))
      setImportUrl('')
    } catch (e) {
      setError(e.message)
    } finally {
      setImporting(false)
    }
  }

  async function submit(e) {
    e.preventDefault()
    setSaving(true)
    setError('')
    try {
      const payload = {
        ...form,
        cook_time: form.cook_time ? Number(form.cook_time) : null,
        prep_time: form.prep_time ? Number(form.prep_time) : null,
        difficulty: form.difficulty || null,
        portions: form.portions ? Number(form.portions) : null,
        freezer_months: form.freezer_months ? Number(form.freezer_months) : null,
        image_path: form.image_path || null,
        kcal_per_portion: toNumberOrNull(form.kcal_per_portion),
        protein_per_portion: toNumberOrNull(form.protein_per_portion),
        source_url: (form.source_url || '').trim() || null,
        tags: form.tags || [],
        ingredients: form.ingredients.filter(i => i.name.trim()),
        steps: stepsToApi(editorSteps),
      }
      if (isEdit) {
        await api.updateRecipe(id, payload)
        if (rescoreHealth && !payload.is_advent) {
          setScoringHealth(true)
          await api.healthReview(id).catch(() => {})
        }
        navigate(`/recipes/${id}`)
      } else {
        const created = await api.createRecipe(payload)
        // New recipes get a healthiness score automatically; a failure here
        // just means the detail page shows "nog niet beoordeeld" + a button.
        // Advent recipes never get a Nutri-Score.
        if (!created.is_advent) {
          setScoringHealth(true)
          await api.healthReview(created.id).catch(() => {})
        }
        navigate(`/recipes/${created.id}`)
      }
    } catch (e) {
      setError(e.message)
      setSaving(false)
      setScoringHealth(false)
    }
  }

  if (loading) return <div className="p-6 text-center text-gray-400">Laden...</div>

  const stepCount = editorSteps.filter(s => s.description.trim()).length
  const recipeNames = ingredientPhase === 'names'
    ? ingredientNamesText.split('\n').map(l => l.trim()).filter(Boolean)
    : form.ingredients.map(i => i.name).filter(n => n.trim())
  const lineQuery = ingredientPhase === 'names' ? normName(currentLine().text) : ''
  const nameSuggestions = lineQuery.length >= 2
    ? catalogNames
      .filter(n => normName(n).includes(lineQuery) && normName(n) !== lineQuery)
      .sort((a, b) => (normName(a).startsWith(lineQuery) ? 0 : 1) - (normName(b).startsWith(lineQuery) ? 0 : 1))
      .slice(0, 6)
    : []
  const missingTags = unknownTags(editorSteps, recipeNames.map(name => ({ name })))

  return (
    <form onSubmit={submit} className="w-full p-4 pb-28 max-w-lg mx-auto">
      <h1 className="text-2xl font-bold text-gray-900 mt-4 mb-6">
        {isEdit ? 'Recept bewerken' : 'Nieuw recept'}
      </h1>

      {!isEdit && (
        <div className="bg-blue-50 border border-blue-200 rounded-xl p-4 mb-6">
          <p className="text-sm font-medium text-blue-800 mb-2 flex items-center gap-2">
            <LinkIcon size={14} /> Importeer van website
          </p>
          <div className="flex gap-2">
            <input
              value={importUrl}
              onChange={e => setImportUrl(e.target.value)}
              placeholder="Plak een URL..."
              className="flex-1 text-sm border border-blue-200 rounded-lg px-3 py-2 focus:outline-none focus:ring-2 focus:ring-blue-400 bg-white"
            />
            <button
              type="button"
              onClick={doImport}
              disabled={importing || !importUrl.trim()}
              className="flex items-center gap-1.5 bg-blue-600 text-white px-3 py-2 rounded-lg text-sm font-medium disabled:opacity-50 hover:bg-blue-700 transition"
            >
              {importing ? <Loader2 size={14} className="animate-spin" /> : 'Import'}
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-xl p-3 mb-4">{error}</div>
      )}

      <section className="space-y-4 mb-6">
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Afbeelding</label>
          <RecipeImagePicker value={form.image_path} onChange={p => set('image_path', p)} />
        </div>
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Naam *</label>
          <input required value={form.name} onChange={e => set('name', e.target.value)}
            className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
        </div>
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Beschrijving</label>
          <textarea rows={2} value={form.description || ''} onChange={e => set('description', e.target.value)}
            className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500 resize-none" />
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Totale tijd (min)</label>
            <input type="number" min="1" value={form.cook_time} onChange={e => set('cook_time', e.target.value)}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
            <p className="text-xs text-gray-400 mt-1">begin tot bord, incl. wachten</p>
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Actieve tijd (min)</label>
            <input type="number" min="1" value={form.prep_time} onChange={e => set('prep_time', e.target.value)}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
            <p className="text-xs text-gray-400 mt-1">handwerk, zonder oven/wachten</p>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Moeilijkheid</label>
            <select value={form.difficulty} onChange={e => set('difficulty', e.target.value)}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500 bg-white">
              <option value="">—</option>
              <option value="easy">Makkelijk</option>
              <option value="medium">Gemiddeld</option>
              <option value="hard">Moeilijk</option>
            </select>
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Keuken</label>
            <input value={form.cuisine_type || ''} onChange={e => set('cuisine_type', e.target.value)}
              placeholder="Italiaans, Aziatisch..."
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Aantal porties</label>
            <input type="number" min="1" value={form.portions} onChange={e => set('portions', e.target.value)}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
          </div>
          {form.is_freezable && (
            <div>
              <label className="block text-sm font-medium text-gray-700 mb-1">Vriezer THT (maanden)</label>
              <input type="number" min="1" value={form.freezer_months} onChange={e => set('freezer_months', e.target.value)}
                placeholder="3"
                className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
            </div>
          )}
        </div>
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">kcal per portie</label>
            <input type="number" min="0" step="any" value={form.kcal_per_portion} onChange={e => set('kcal_per_portion', e.target.value)}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
          </div>
          <div>
            <label className="block text-sm font-medium text-gray-700 mb-1">Eiwit per portie (g)</label>
            <input type="number" min="0" step="any" value={form.protein_per_portion} onChange={e => set('protein_per_portion', e.target.value)}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
          </div>
        </div>
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Bron-URL</label>
          <input type="url" value={form.source_url} onChange={e => set('source_url', e.target.value)}
            placeholder="https://..."
            className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
        </div>
        <div>
          <label className="block text-sm font-medium text-gray-700 mb-1">Tags</label>
          <div className="flex flex-wrap gap-2">
            {[...STANDARD_TAGS, ...(form.tags || []).filter(t => !STANDARD_TAGS.includes(t))].map(tag => {
              const on = (form.tags || []).includes(tag)
              return (
                <button type="button" key={tag} onClick={() => toggleTag(tag)} aria-pressed={on}
                  className={`text-xs px-2.5 py-1 rounded-full border transition ${on ? 'bg-green-600 border-green-600 text-white' : 'border-gray-200 text-gray-600 hover:bg-gray-50'}`}>
                  {tag}
                </button>
              )
            })}
          </div>
          <div className="flex gap-2 mt-2">
            <input value={newTag} onChange={e => setNewTag(e.target.value)}
              onKeyDown={e => { if (e.key === 'Enter') { e.preventDefault(); addCustomTag() } }}
              placeholder="Andere tag..."
              className="flex-1 border border-gray-200 rounded-xl px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
            <button type="button" onClick={addCustomTag} className="text-sm text-green-600 font-medium px-2">Toevoegen</button>
          </div>
        </div>
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" checked={form.is_vegetarian} onChange={e => set('is_vegetarian', e.target.checked)}
              className="w-4 h-4 rounded accent-green-600" />
            <span>Vegetarisch</span>
          </label>
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" checked={form.is_vegan} onChange={e => {
              set('is_vegan', e.target.checked)
              if (e.target.checked) set('is_vegetarian', true)
            }} className="w-4 h-4 rounded accent-green-600" />
            <span>Vegan</span>
          </label>
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" checked={form.is_side_dish} onChange={e => set('is_side_dish', e.target.checked)}
              className="w-4 h-4 rounded accent-green-600" />
            <span>Bijgerecht</span>
          </label>
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" checked={form.is_baking} onChange={e => set('is_baking', e.target.checked)}
              className="w-4 h-4 rounded accent-green-600" />
            <span>Bakken</span>
          </label>
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" checked={form.is_advent} onChange={e => set('is_advent', e.target.checked)}
              className="w-4 h-4 rounded accent-green-600" />
            <span>Advent</span>
          </label>
          <label className="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" checked={form.is_freezable} onChange={e => set('is_freezable', e.target.checked)}
              className="w-4 h-4 rounded accent-green-600" />
            <span>Invriesbaar</span>
          </label>
        </div>
      </section>

      {/* Ingredients */}
      <section className="mb-6">
        <div className="flex items-center justify-between mb-3">
          <h2 className="text-base font-semibold text-gray-900">Ingrediënten</h2>
          {ingredientPhase === 'amounts' && (
            <button type="button" onClick={backToIngredientNames}
              className="flex items-center gap-1 text-xs text-gray-400 hover:text-gray-600 transition">
              <ChevronLeft size={13} /> Namen bewerken
            </button>
          )}
        </div>

        {ingredientPhase === 'names' ? (
          <div>
            <textarea
              ref={namesRef}
              value={ingredientNamesText}
              onChange={e => { setIngredientNamesText(e.target.value); setNamesCaret(e.target.selectionStart) }}
              onClick={e => setNamesCaret(e.target.selectionStart)}
              onKeyUp={e => setNamesCaret(e.target.selectionStart)}
              placeholder={'Bloem\nSuiker\nEieren\n...'}
              rows={6}
              className="w-full border border-gray-200 rounded-xl px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500 resize-none"
            />
            {nameSuggestions.length > 0 && (
              <div className="flex flex-wrap gap-1.5 mt-1" data-testid="name-suggestions">
                {nameSuggestions.map(n => (
                  <button key={n} type="button" onMouseDown={e => { e.preventDefault(); applyNameSuggestion(n) }}
                    className="text-xs px-2 py-1 rounded-full border border-green-200 bg-green-50 text-green-800 hover:bg-green-100">
                    {n}
                  </button>
                ))}
              </div>
            )}
            <p className="text-xs text-gray-400 mt-1 mb-2">Één ingrediënt per regel. Tik op een voorstel om de bestaande schrijfwijze te gebruiken.</p>
            <button
              type="button"
              onClick={confirmIngredientNames}
              disabled={!ingredientNamesText.trim()}
              className="flex items-center gap-1 text-sm text-green-600 hover:text-green-700 font-medium disabled:opacity-40 transition"
            >
              Hoeveelheden invullen <ChevronRight size={14} />
            </button>
          </div>
        ) : (
          <div className="space-y-2">
            {form.ingredients.length === 0 && (
              <p className="text-sm text-gray-400 italic">Geen ingrediënten. Ga terug om namen in te voeren.</p>
            )}
            <datalist id="catalog-names">
              {catalogNames.map(n => <option key={n} value={n} />)}
            </datalist>
            {form.ingredients.map((ing, i) => (
              <div key={i} className="flex gap-2 items-center">
                <input
                  value={ing.amount}
                  onChange={e => updateIngredient(i, 'amount', e.target.value)}
                  placeholder="Hoev."
                  className="w-20 border border-gray-200 rounded-lg px-2 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-green-500"
                />
                <input
                  value={ing.unit}
                  onChange={e => updateIngredient(i, 'unit', e.target.value)}
                  placeholder="Eenh."
                  className="w-16 border border-gray-200 rounded-lg px-2 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-green-500"
                />
                <input
                  value={ing.name}
                  list="catalog-names"
                  onChange={e => updateIngredient(i, 'name', e.target.value)}
                  className="flex-1 border border-gray-200 rounded-lg px-2 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-green-500"
                />
                <button type="button" onClick={() => removeIngredient(i)}
                  className="text-gray-400 hover:text-red-500 transition shrink-0">
                  <X size={16} />
                </button>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Steps */}
      <section className="mb-8">
        <div className="flex items-center justify-between mb-3">
          <h2 className="text-base font-semibold text-gray-900">Bereiding</h2>
          {stepCount > 0 && (
            <span className="text-xs text-gray-400">{stepCount} stap{stepCount !== 1 ? 'pen' : ''}</span>
          )}
        </div>
        <StepEditor
          steps={editorSteps}
          onChange={setEditorSteps}
          recipeNames={recipeNames}
          catalogNames={catalogNames}
          onNewIngredient={addIngredientFromStep}
        />
        {missingTags.length > 0 && (
          <p className="mt-3 text-xs bg-amber-50 border border-amber-200 text-amber-800 rounded-lg px-3 py-2" data-testid="unknown-tags">
            Niet in de ingrediëntenlijst: {missingTags.join(', ')}. In de kooksessie staat daar geen hoeveelheid bij.
            Je kunt gewoon opslaan.
          </p>
        )}
      </section>

      {isEdit && (
        <label className="flex items-center gap-2 text-sm text-gray-600 cursor-pointer mb-8">
          <input type="checkbox" checked={rescoreHealth} onChange={e => setRescoreHealth(e.target.checked)}
            className="w-4 h-4 rounded accent-green-600" />
          <span>Gezondheidsscore opnieuw bepalen na opslaan</span>
        </label>
      )}

      <div className="w-full fixed bottom-16 left-0 right-0 bg-white border-t border-gray-100 px-4 py-3 max-w-lg mx-auto">
        <div className="flex gap-3">
          <button type="button" onClick={() => navigate(-1)}
            className="flex-1 py-2.5 border border-gray-200 rounded-xl text-sm font-medium text-gray-600 hover:bg-gray-50 transition">
            Annuleren
          </button>
          <button type="submit" disabled={saving}
            className="flex-1 py-2.5 bg-green-600 text-white rounded-xl text-sm font-medium hover:bg-green-700 disabled:opacity-60 transition flex items-center justify-center gap-2">
            {saving && <Loader2 size={14} className="animate-spin" />}
            {scoringHealth ? 'Gezondheid beoordelen…' : isEdit ? 'Opslaan' : 'Recept aanmaken'}
          </button>
        </div>
      </div>
    </form>
  )
}
