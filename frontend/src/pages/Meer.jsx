import { Link } from 'react-router-dom'
import { BookOpen, Settings, Library, Route as RouteIcon, Trophy, Upload, ChevronRight, Sparkles } from 'lucide-react'

const MEER_ITEMS = [
  { to: '/recipes', icon: BookOpen, label: 'Recepten', sub: 'Alle recepten, recent gekookt en best beoordeeld' },
  { to: '/settings', icon: Settings, label: 'Instellingen', sub: 'Wie ben jij, app-versie, gezondheidsscores' },
  { to: '/boodschappen/catalogus', icon: Library, label: 'Boodschappen-catalogus', sub: 'Ingrediënten, AH-producten, meestal in huis' },
  { to: '/boodschappen/instellingen', icon: RouteIcon, label: 'Afdelingen (looproute)', sub: 'Volgorde van de winkel' },
  { to: '/punten/instellingen', icon: Trophy, label: 'Punten-instellingen', sub: 'Activiteiten, regels en mijlpalen' },
  { to: '/opschonen', icon: Sparkles, label: 'Opschonen', sub: 'Vriezer-recepten omzetten en dubbele catalogusnamen samenvoegen' },
  { to: '/importeren', icon: Upload, label: 'Importeren', sub: 'Recepten, planning, punten, catalogus of workoutschema uit JSON' },
]

export function Meer() {
  return (
    <div className="w-full p-4 pb-28 max-w-lg mx-auto">
      <h1 className="text-2xl font-bold text-gray-900 mt-4 mb-4">Meer</h1>
      <ul className="bg-white border border-gray-100 rounded-xl shadow-sm divide-y divide-gray-100 stagger">
        {MEER_ITEMS.map(({ to, icon: Icon, label, sub }) => (
          <li key={to}>
            <Link to={to} className="flex items-center gap-3 px-4 py-3.5 hover:bg-gray-50 transition">
              <Icon size={20} className="text-green-600 shrink-0" />
              <div className="flex-1 min-w-0">
                <div className="font-medium text-gray-900">{label}</div>
                <div className="text-xs text-gray-500 truncate">{sub}</div>
              </div>
              <ChevronRight size={18} className="text-gray-300 shrink-0" />
            </Link>
          </li>
        ))}
      </ul>
    </div>
  )
}
