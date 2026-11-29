import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { InlineConfirm } from '../components/InlineConfirm'
import { ArrowDown, ArrowLeft, ArrowUp, Plus, Trash2 } from 'lucide-react'

// Departments in walking-route order. The shopping list follows this order.

function DeptRow({ dept, first, last, onMove, onData, setErr }) {
  const [name, setName] = useState(dept.naam)
  const [confirm, setConfirm] = useState(false)
  useEffect(() => setName(dept.naam), [dept.naam])

  async function rename() {
    if (!name.trim() || name.trim() === dept.naam) { setName(dept.naam); return }
    try { onData(await api.renameDepartment(dept.id, name.trim())) } catch (e) { setErr(e.message); setName(dept.naam) }
  }

  return (
    <li className="border-b border-gray-100 last:border-0 px-2 py-2">
      <div className="flex items-center gap-1">
        <input value={name} onChange={e => setName(e.target.value)} onBlur={rename}
          onKeyDown={e => { if (e.key === 'Enter') e.target.blur() }} aria-label={`Naam afdeling ${dept.naam}`}
          className="flex-1 min-w-0 border border-transparent hover:border-gray-200 focus:border-gray-200 rounded-lg px-2 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
        <button disabled={first} onClick={() => onMove(-1)} aria-label={`${dept.naam} omhoog`} className="p-2 text-gray-500 disabled:opacity-30"><ArrowUp size={18} /></button>
        <button disabled={last} onClick={() => onMove(1)} aria-label={`${dept.naam} omlaag`} className="p-2 text-gray-500 disabled:opacity-30"><ArrowDown size={18} /></button>
        <button onClick={() => setConfirm(true)} aria-label={`${dept.naam} verwijderen`} className="p-2 text-gray-400 hover:text-red-600"><Trash2 size={18} /></button>
      </div>
      {confirm && (
        <InlineConfirm text={`'${dept.naam}' verwijderen? Ingrediënten in deze afdeling krijgen geen afdeling.`}
          onCancel={() => setConfirm(false)}
          onConfirm={async () => { setConfirm(false); try { onData(await api.deleteDepartment(dept.id)) } catch (e) { setErr(e.message) } }} />
      )}
    </li>
  )
}

export function BoodschappenInstellingen() {
  const [depts, setDepts] = useState(null)
  const [err, setErr] = useState('')
  const [newName, setNewName] = useState('')

  useEffect(() => { api.getDepartments().then(setDepts).catch(e => setErr(e.message)) }, [])

  async function move(i, delta) {
    const ids = depts.map(d => d.id)
    const j = i + delta
    ;[ids[i], ids[j]] = [ids[j], ids[i]]
    setDepts(ids.map(id => depts.find(d => d.id === id)))
    try { setDepts(await api.reorderDepartments(ids)) } catch (e) { setErr(e.message) }
  }

  async function add(e) {
    e.preventDefault()
    if (!newName.trim()) return
    try { setDepts(await api.addDepartment(newName.trim())); setNewName('') } catch (e2) { setErr(e2.message) }
  }

  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <Link to="/boodschappen" className="flex items-center gap-1 text-sm text-gray-500 mt-2"><ArrowLeft size={16} /> Boodschappen</Link>
      <h1 className="text-2xl font-bold text-gray-900 mt-2 mb-1">Afdelingen</h1>
      <p className="text-sm text-gray-500 mb-3">
        Zet ze in de volgorde waarin je door de winkel loopt. De boodschappenlijst volgt deze volgorde.
        Tik op een naam om die te wijzigen.
      </p>
      {err && <div className="bg-red-50 border border-red-200 text-red-700 text-sm rounded-lg p-2 mb-3" role="alert">{err}</div>}
      {!depts ? <div className="text-center py-8 text-gray-400">Laden...</div> : (
        <ul className="rounded-xl border border-gray-100 shadow-sm bg-white">
          {depts.map((d, i) => (
            <DeptRow key={d.id} dept={d} first={i === 0} last={i === depts.length - 1}
              onMove={(delta) => move(i, delta)} onData={setDepts} setErr={setErr} />
          ))}
        </ul>
      )}
      <form onSubmit={add} className="flex gap-2 mt-3">
        <input value={newName} onChange={e => setNewName(e.target.value)} placeholder="Nieuwe afdeling" aria-label="Nieuwe afdeling"
          className="flex-1 min-w-0 border border-gray-200 rounded-lg px-3 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-green-500" />
        <button type="submit" disabled={!newName.trim()} className="flex items-center gap-1 bg-green-600 text-white px-3 rounded-lg text-sm disabled:opacity-50">
          <Plus size={16} /> Toevoegen
        </button>
      </form>
      <Link to="/boodschappen/catalogus" className="inline-block mt-4 text-sm underline text-gray-500">Naar de catalogus</Link>
    </div>
  )
}
