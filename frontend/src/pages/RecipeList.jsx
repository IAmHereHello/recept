import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { StarRating } from '../components/StarRating'
import { Badge } from '../components/Badge'
import { HealthBadge } from '../components/HealthBadge'
import { Plus, Search, ChefHat, Filter, Archive, ArchiveRestore } from 'lucide-react'

const DIFFICULTIES = ['', 'easy', 'medium', 'hard']
const DIFF_LABELS = { easy: 'Makkelijk', medium: 'Gemiddeld', hard: 'Moeilijk' }

export function RecipeList() {
  const [recipes, setRecipes] = useState([])
  const [search, setSearch] = useState('')
  const [vegetarian, setVegetarian] = useState(null)
  const [baking, setBaking] = useState(null)
  const [advent, setAdvent] = useState(null)
  const [difficulty, setDifficulty] = useState('')
  const [loading, setLoading] = useState(true)
  // Archived recipes (e.g. old "(uit de vriezer)" stand-ins) are hidden unless "Archief" is on.
  const [archive, setArchive] = useState(false)

  useEffect(() => {
    setLoading(true)
    api.getRecipes({ vegetarian, baking, advent, difficulty: difficulty || undefined, archived: archive ? true : undefined })
      .then(setRecipes)
      .finally(() => setLoading(false))
  }, [vegetarian, baking, advent, difficulty, archive])

  async function restore(e, r) {
    e.preventDefault()
    await api.unarchiveRecipe(r.id)
    setRecipes(list => list.filter(x => x.id !== r.id))
  }

  const filtered = recipes.filter(r =>
    r.name.toLowerCase().includes(search.toLowerCase())
  )

  // Highlights only on the plain, unfiltered list (they'd be confusing next
  // to search results).
  const showHighlights = !loading && !archive && !search && vegetarian === null && baking === null && advent === null && !difficulty
  const recent = recipes.filter(r => r.last_cooked)
    .sort((a, b) => b.last_cooked.localeCompare(a.last_cooked)).slice(0, 8)
  const topRated = recipes.filter(r => r.avg_rating)
    .sort((a, b) => b.avg_rating - a.avg_rating).slice(0, 8)

  return (
    <div className="w-full p-4 pb-24 max-w-lg mx-auto">
      <div className="flex items-center justify-between mb-4 mt-4">
        <h1 className="text-2xl font-bold text-gray-900">Recepten</h1>
        <Link
          to="/recipes/new"
          className="flex items-center gap-1.5 bg-green-600 text-white px-3 py-2 rounded-lg text-sm font-medium hover:bg-green-700 transition"
        >
          <Plus size={16} /> Recept
        </Link>
      </div>

      <div className="relative mb-3">
        <Search size={16} className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400" />
        <input
          value={search}
          onChange={e => setSearch(e.target.value)}
          placeholder="Zoek recept..."
          className="w-full pl-9 pr-4 py-2.5 bg-white border border-gray-200 rounded-xl text-sm focus:outline-none focus:ring-2 focus:ring-green-500"
        />
      </div>

      <div className="flex gap-2 mb-4 flex-wrap">
        <button
          onClick={() => setVegetarian(vegetarian === null ? true : null)}
          className={`px-3 py-1.5 rounded-full text-sm font-medium border transition
            ${vegetarian ? 'bg-green-600 text-white border-green-600' : 'bg-white text-gray-600 border-gray-200'}`}
        >
          🌱 Vegetarisch
        </button>
        <button
          onClick={() => setBaking(baking === null ? true : null)}
          className={`px-3 py-1.5 rounded-full text-sm font-medium border transition
            ${baking ? 'bg-green-600 text-white border-green-600' : 'bg-white text-gray-600 border-gray-200'}`}
        >
          🍞 Bakken
        </button>
        <button
          onClick={() => setAdvent(advent === null ? true : null)}
          className={`px-3 py-1.5 rounded-full text-sm font-medium border transition
            ${advent ? 'bg-green-600 text-white border-green-600' : 'bg-white text-gray-600 border-gray-200'}`}
        >
          🕯️ Advent
        </button>
        {DIFFICULTIES.filter(Boolean).map(d => (
          <button
            key={d}
            onClick={() => setDifficulty(difficulty === d ? '' : d)}
            className={`px-3 py-1.5 rounded-full text-sm font-medium border transition
              ${difficulty === d ? 'bg-green-600 text-white border-green-600' : 'bg-white text-gray-600 border-gray-200'}`}
          >
            {DIFF_LABELS[d]}
          </button>
        ))}
        <button
          onClick={() => setArchive(a => !a)}
          aria-pressed={archive}
          className={`px-3 py-1.5 rounded-full text-sm font-medium border transition flex items-center gap-1
            ${archive ? 'bg-gray-700 text-white border-gray-700' : 'bg-white text-gray-500 border-gray-200'}`}
        >
          <Archive size={13} /> Toon archief
        </button>
      </div>
      {archive && <p className="text-xs text-gray-500 mb-3">Gearchiveerde recepten: niet in lijsten, kiezers en suggesties. Beoordelingen blijven bewaard.</p>}

      {showHighlights && (
        <>
          <Highlights title="Recent gekookt" recipes={recent} />
          <Highlights title="Best beoordeeld" recipes={topRated} rating />
          {(recent.length > 0 || topRated.length > 0) && (
            <h2 className="text-sm font-semibold text-gray-900 mb-2">Alle recepten</h2>
          )}
        </>
      )}

      {loading ? (
        <div className="text-center py-16 text-gray-400">Laden...</div>
      ) : filtered.length === 0 ? (
        <div className="text-center py-16 text-gray-400">
          <ChefHat size={48} className="mx-auto mb-3 opacity-30" />
          <p>Geen recepten gevonden.</p>
        </div>
      ) : (
        <div className="space-y-3">
          {filtered.map(r => (
            <Link
              key={r.id}
              to={`/recipes/${r.id}`}
              className="flex gap-3 bg-white rounded-xl p-3 border border-gray-100 shadow-sm hover:shadow-md transition"
            >
              {r.cover_photo ? (
                <img src={r.cover_photo} alt="" className="w-20 h-20 rounded-lg object-cover shrink-0" />
              ) : (
                <div className="w-20 h-20 rounded-lg bg-gray-100 flex items-center justify-center shrink-0">
                  <ChefHat size={28} className="text-gray-300" />
                </div>
              )}
              <div className="flex-1 min-w-0">
                <div className="font-semibold text-gray-900">{r.name}</div>
                {r.description && (
                  <div className="text-sm text-gray-500 truncate mt-0.5">{r.description}</div>
                )}
                <div className="flex items-center gap-2 mt-1.5 flex-wrap">
                  {r.avg_rating && <StarRating value={r.avg_rating} readonly size={4} />}
                  <HealthBadge grade={r.health_grade} title={r.health_score != null ? `Gezondheid ${r.health_score}/100` : undefined} />
                  {r.is_vegan && <Badge color="emerald">Vegan</Badge>}
                  {!r.is_vegan && r.is_vegetarian && <Badge color="green">Veggie</Badge>}
                  {r.cuisine_type && <Badge>{r.cuisine_type}</Badge>}
                  {r.difficulty && <Badge color="amber">{DIFF_LABELS[r.difficulty]}</Badge>}
                </div>
              </div>
              {r.archived_at && (
                <button onClick={(e) => restore(e, r)} className="self-center flex items-center gap-1 text-xs text-green-700 border border-green-600 px-2 py-1 rounded-lg shrink-0">
                  <ArchiveRestore size={12} /> Terugzetten
                </button>
              )}
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}

function Highlights({ title, recipes, rating = false }) {
  if (recipes.length === 0) return null
  return (
    <section className="mb-5">
      <h2 className="text-sm font-semibold text-gray-900 mb-2">{title}</h2>
      <div className="flex gap-3 overflow-x-auto pb-1 -mx-4 px-4 snap-x">
        {recipes.map(r => (
          <Link key={r.id} to={`/recipes/${r.id}`} className="w-28 shrink-0 snap-start">
            {r.cover_photo ? (
              <img src={r.cover_photo} alt="" className="w-28 h-20 rounded-lg object-cover" />
            ) : (
              <div className="w-28 h-20 rounded-lg bg-gray-100 flex items-center justify-center">
                <ChefHat size={24} className="text-gray-300" />
              </div>
            )}
            <div className="text-xs font-medium text-gray-900 mt-1 line-clamp-2">{r.name}</div>
            {rating && r.avg_rating && <StarRating value={r.avg_rating} readonly size={3} />}
          </Link>
        ))}
      </div>
    </section>
  )
}
