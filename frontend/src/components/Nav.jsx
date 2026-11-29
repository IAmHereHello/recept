import { Link, useLocation } from 'react-router-dom'
import { Home, Calendar, Dumbbell, Menu } from 'lucide-react'

// Four tabs. Pages without their own tab light up the tab they're reached from.
const links = [
  { to: '/', icon: Home, label: 'Home', match: p => p === '/' },
  {
    to: '/plan', icon: Calendar, label: 'Planner',
    match: p => p.startsWith('/plan') || p.startsWith('/recipes') || p.startsWith('/vriezer') || p.startsWith('/voorkeuren')
      || (p.startsWith('/boodschappen') && !p.startsWith('/boodschappen/')),
  },
  { to: '/fitness', icon: Dumbbell, label: 'Fitness', match: p => p.startsWith('/fitness') || p.startsWith('/gewicht') || p === '/punten' },
  {
    to: '/meer', icon: Menu, label: 'Meer',
    match: p => ['/meer', '/settings', '/importeren', '/overzicht', '/punten/', '/boodschappen/'].some(x => p.startsWith(x)),
  },
]

export function Nav() {
  const { pathname } = useLocation()
  return (
    <nav className="fixed bottom-0 left-0 right-0 bg-white border-t border-gray-200 z-50 safe-bottom">
      <div className="flex justify-around max-w-lg mx-auto">
        {links.map(({ to, icon: Icon, label, match }) => {
          const active = match(pathname)
          return (
            <Link
              key={to}
              to={to}
              aria-current={active ? 'page' : undefined}
              className={`flex-1 flex flex-col items-center gap-0.5 px-2 py-3 text-xs font-medium transition-colors
                ${active ? 'text-green-600' : 'text-gray-500 hover:text-gray-700'}`}
            >
              <Icon size={22} />
              <span>{label}</span>
            </Link>
          )
        })}
      </div>
    </nav>
  )
}
