import { BrowserRouter, Routes, Route } from 'react-router-dom'
import { Nav } from './components/Nav'
import { ReviewGate } from './components/ReviewGate'
import { ActiveSessionBanner } from './components/ActiveSessionBanner'
import { EdgeGlow } from './components/motion'
import { CookingSessionRejoin } from './components/CookingSessionRejoin'
import { PersistentTimerBar } from './components/PersistentTimerBar'
import { Home } from './pages/Home'
import { RecipeList } from './pages/RecipeList'
import { RecipeDetail } from './pages/RecipeDetail'
import { RecipePrint } from './pages/RecipePrint'
import { RecipeForm } from './pages/RecipeForm'
import { CookingMode } from './pages/CookingMode'
import { Planner } from './pages/Planner'
import { Vriezer } from './pages/Vriezer'
import { Settings } from './pages/Settings'
import { Importeren } from './pages/Importeren'
import { Voorkeuren } from './pages/Voorkeuren'
import { Overzicht } from './pages/Overzicht'
import { Gewicht } from './pages/Gewicht'
import { Punten } from './pages/Punten'
import { PuntenInstellingen } from './pages/PuntenInstellingen'
import { Boodschappen } from './pages/Boodschappen'
import { Catalogus } from './pages/Catalogus'
import { BoodschappenInstellingen } from './pages/BoodschappenInstellingen'
import { Fitness } from './pages/Fitness'
import { Meer } from './pages/Meer'
import { Opschonen } from './pages/Opschonen'
import { WorkoutStart } from './pages/WorkoutStart'
import { WorkoutLog } from './pages/WorkoutLog'
import { FitnessGeschiedenis, FitnessOefening } from './pages/FitnessGeschiedenis'
import { Oefenvoorkeuren } from './pages/Oefenvoorkeuren'
import { Beoordelen } from './pages/Beoordelen'

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/recipes" element={<RecipeList />} />
        <Route path="/recipes/new" element={<RecipeForm />} />
        <Route path="/recipes/:id" element={<RecipeDetail />} />
        <Route path="/recipes/:id/edit" element={<RecipeForm />} />
        <Route path="/recipes/:id/cook" element={<CookingMode />} />
        <Route path="/recipes/:id/print" element={<RecipePrint />} />
        <Route path="/plan" element={<Planner />} />
        <Route path="/vriezer" element={<Vriezer />} />
        <Route path="/gewicht" element={<Gewicht />} />
        <Route path="/punten" element={<Punten />} />
        <Route path="/punten/instellingen" element={<PuntenInstellingen />} />
        <Route path="/boodschappen" element={<Boodschappen />} />
        <Route path="/boodschappen/catalogus" element={<Catalogus />} />
        <Route path="/boodschappen/instellingen" element={<BoodschappenInstellingen />} />
        <Route path="/settings" element={<Settings />} />
        <Route path="/importeren" element={<Importeren />} />
        <Route path="/importeren/:soort" element={<Importeren />} />
        <Route path="/voorkeuren" element={<Voorkeuren />} />
        <Route path="/overzicht" element={<Overzicht />} />
        <Route path="/fitness" element={<Fitness />} />
        <Route path="/fitness/start" element={<WorkoutStart />} />
        <Route path="/fitness/workout/:id" element={<WorkoutLog />} />
        <Route path="/fitness/geschiedenis" element={<FitnessGeschiedenis />} />
        <Route path="/fitness/oefening" element={<FitnessOefening />} />
        <Route path="/fitness/oefenvoorkeuren" element={<Oefenvoorkeuren />} />
        <Route path="/meer" element={<Meer />} />
        <Route path="/beoordelen" element={<Beoordelen />} />
        <Route path="/opschonen" element={<Opschonen />} />
      </Routes>
      <Nav />
      <ReviewGate />
      <ActiveSessionBanner />
      <CookingSessionRejoin />
      <PersistentTimerBar />
      <EdgeGlow />
    </BrowserRouter>
  )
}
