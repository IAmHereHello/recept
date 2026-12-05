const BASE = '/api'

async function req(method, path, body, isFormData = false) {
  const opts = { method, headers: {} }
  if (body && !isFormData) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  } else if (isFormData) {
    opts.body = body
  }
  const res = await fetch(BASE + path, opts)
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }))
    // detail is usually a string; some endpoints (e.g. a weight 409) send an
    // object with a message plus extra data, kept on error.detail for callers.
    const message = typeof err.detail === 'string' ? err.detail : err.detail?.message
    const error = new Error(message || 'Request failed')
    error.status = res.status
    error.detail = err.detail
    throw error
  }
  if (res.status === 204) return null
  return res.json()
}

export const api = {
  // Recipes
  getRecipes: (params = {}) => {
    const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v != null))
    return req('GET', `/recipes/${q.toString() ? '?' + q : ''}`)
  },
  getRecipe: (id) => req('GET', `/recipes/${id}`),
  createRecipe: (data) => req('POST', '/recipes/', data),
  updateRecipe: (id, data) => req('PUT', `/recipes/${id}`, data),
  deleteRecipe: (id) => req('DELETE', `/recipes/${id}`),
  archiveRecipe: (id) => req('POST', `/recipes/${id}/archive`),
  unarchiveRecipe: (id) => req('POST', `/recipes/${id}/unarchive`),
  healthReview: (id) => req('POST', `/recipes/${id}/health-review`),
  healthReviewBulk: () => req('POST', '/recipes/health-review/bulk'),
  uploadRecipeImage: (file) => {
    const fd = new FormData()
    fd.append('file', file)
    return req('POST', '/recipes/image', fd, true)
  },
  recipeImageFromUrl: (url) => req('POST', '/recipes/image-from-url', { url }),
  getPrintStatus: () => req('GET', '/print/status'),
  printRecipe: (id) => req('POST', `/recipes/${id}/print`),

  // Cook sessions
  getSessions: (recipeId) => req('GET', `/sessions/recipe/${recipeId}`),
  createSession: (data) => req('POST', '/sessions/', data),
  logMeal: (data) => req('POST', '/sessions/log', data),
  rateSession: (sessionId, data) => req('POST', `/sessions/${sessionId}/rate`, data),
  deleteRating: (sessionId, user) => req('DELETE', `/sessions/${sessionId}/rate/${user}`),
  getPendingReviews: (user) => req('GET', `/sessions/pending/${user}`),
  getSession: (sessionId) => req('GET', `/sessions/${sessionId}`),
  uploadPhoto: (sessionId, file, uploadedBy) => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('uploaded_by', uploadedBy)
    return req('POST', `/sessions/${sessionId}/photo`, fd, true)
  },
  deletePhoto: (sessionId, photoId) => req('DELETE', `/sessions/${sessionId}/photo/${photoId}`),
  advanceStep: (sessionId, stepIndex) => req('POST', `/sessions/${sessionId}/step`, { step_index: stepIndex }),
  startTimer: (sessionId, seconds) => req('POST', `/sessions/${sessionId}/timer`, { seconds }),
  clearTimer: (sessionId) => req('DELETE', `/sessions/${sessionId}/timer`),
  finishCooking: (sessionId) => req('POST', `/sessions/${sessionId}/finish`),
  getActiveSession: () => req('GET', '/sessions/active'),
  getInProgressSessions: () => req('GET', '/sessions/in-progress'),
  touchSession: (sessionId) => req('POST', `/sessions/${sessionId}/touch`),
  deleteSession: (sessionId) => req('DELETE', `/sessions/${sessionId}`),
  createSessionGroup: (recipeIds, cookedBy) => req('POST', '/sessions/group', { recipe_ids: recipeIds, cooked_by: cookedBy }),
  getSessionGroup: (groupId) => req('GET', `/sessions/group/${groupId}`),
  confirmStepTime: (logId, counted) => req('POST', `/sessions/step-time/${logId}/confirm`, { counted }),

  // Planner
  getWeek: (weekStart) => req('GET', `/plan/${weekStart}`),
  suggestWeek: (weekStart, vegetarianOnly = false, excludeRecipeIds = []) =>
    req('POST', `/plan/suggest/${weekStart}?vegetarian_only=${vegetarianOnly}`, { exclude_recipe_ids: excludeRecipeIds }),
  suggestDay: (weekStart, day, vegetarianOnly = false, excludeRecipeIds = []) =>
    req('POST', `/plan/suggest/${weekStart}/${day}?vegetarian_only=${vegetarianOnly}`, { exclude_recipe_ids: excludeRecipeIds }),
  setSlot: (weekStart, day, slot, data) => req('PUT', `/plan/${weekStart}/${day}/${slot}`, data),
  clearSlot: (weekStart, day, slot) => req('DELETE', `/plan/${weekStart}/${day}/${slot}`),
  // What one person eats in a slot: { soort: gedeeld|niets|recept|vriezer|elders, recept_id, vriezer_id, porties, label, kcal }
  setSlotPerson: (weekStart, day, slot, person, data) => req('PUT', `/plan/${weekStart}/${day}/${slot}/persoon/${person}`, data),
  getGroceries: (weekStart) => req('POST', '/plan/grocery', { week_start: weekStart }),
  addSideDish: (weekStart, day, slot, recipeId) => req('POST', `/plan/${weekStart}/${day}/${slot}/sides`, { recipe_id: recipeId }),
  removeSideDish: (weekStart, day, slot, recipeId) => req('DELETE', `/plan/${weekStart}/${day}/${slot}/sides/${recipeId}`),

  // Tags, preferences, JSON import and read-out (weekmenu)
  getTags: () => req('GET', '/recipes/tags'),
  getPreferences: () => req('GET', '/preferences/'),
  createPreference: (data) => req('POST', '/preferences/', data),
  updatePreference: (id, data) => req('PUT', `/preferences/${id}`, data),
  deletePreference: (id) => req('DELETE', `/preferences/${id}`),
  getVriezerMigratie: () => req('GET', '/opschonen/vriezer/voorstel'),
  runVriezerMigratie: (keuzes) => req('POST', '/opschonen/vriezer/uitvoeren', { keuzes }),
  getCatalogusOpschonen: () => req('GET', '/opschonen/catalogus/voorstel'),
  runCatalogusOpschonen: (groepen) => req('POST', '/opschonen/catalogus/uitvoeren', { groepen }),
  importJson: (kind, payload) => req('POST', `/import/json/${kind}`, payload),
  getExport: (week) => req('GET', `/export${week ? `?week=${week}` : ''}`),

  // Import
  importUrl: (url) => req('POST', '/import/', { url }),

  // Freezer
  getFreezerItems: () => req('GET', '/freezer/'),
  createFreezerItem: (data) => req('POST', '/freezer/', data),
  consumeFreezerItem: (id, data) => req('POST', `/freezer/${id}/consume`, data),
  setFreezerItemExpiry: (id, data) => req('POST', `/freezer/${id}/expires`, data),
  deleteFreezerItem: (id) => req('DELETE', `/freezer/${id}`),
  // Vriezervoorraad (dishes and loose ingredients, reserved / free, history)
  getFreezerStock: () => req('GET', '/freezer/voorraad'),
  getFreezerStockItem: (id) => req('GET', `/freezer/voorraad/${id}`),
  addFreezerStock: (data) => req('POST', '/freezer/voorraad', data),
  updateFreezerStock: (id, data) => req('PUT', `/freezer/voorraad/${id}`, data),
  deleteFreezerStock: (id) => req('DELETE', `/freezer/voorraad/${id}`),
  takeOutFreezerStock: (id, hoeveelheid, persoon) => req('POST', `/freezer/voorraad/${id}/uithalen`, { hoeveelheid, persoon }),
  bookOutFreezerMeal: (id, datum, vak) => req('POST', `/freezer/voorraad/${id}/afboeken`, { datum, vak }),
  getFreezerHistory: (dagen = 30) => req('GET', `/freezer/geschiedenis?dagen=${dagen}`),

  // Vriezerplan (freezer reminders) and push notifications
  getFreezerPlan: () => req('GET', '/vriezerplan'),
  addFreezerReminder: (data) => req('POST', '/vriezerplan', data),
  updateFreezerReminder: (id, data) => req('PUT', `/vriezerplan/${id}`, data),
  deleteFreezerReminder: (id) => req('DELETE', `/vriezerplan/${id}`),
  setFreezerReminderStatus: (id, status, persoon) => req('POST', `/vriezerplan/${id}/status`, { status, persoon }),
  getReminderSettings: () => req('GET', '/vriezerplan/instellingen'),
  updateReminderSettings: (data) => req('PUT', '/vriezerplan/instellingen', data),
  getPushKey: () => req('GET', '/vriezerplan/push/sleutel'),
  subscribePush: (data) => req('POST', '/vriezerplan/apparaten', data),
  checkPushDevice: (endpoint) => req('POST', '/vriezerplan/apparaten/check', { endpoint }),
  unsubscribePush: (endpoint) => req('POST', '/vriezerplan/apparaten/afmelden', { endpoint }),
  removePushDevice: (id) => req('DELETE', `/vriezerplan/apparaten/${id}`),
  testPush: (endpoint) => req('POST', '/vriezerplan/push/test', { endpoint }),
  getNotificationKinds: (endpoint) => req('POST', '/vriezerplan/apparaten/soorten', { endpoint }),
  setNotificationKind: (endpoint, soort, aan) => req('PUT', '/vriezerplan/apparaten/soorten', { endpoint, soort, aan }),

  // Beoordelen na het eten
  getOpenRatings: (persoon, datum, vak) => {
    const q = new URLSearchParams(Object.entries({ persoon, datum, vak }).filter(([, v]) => v))
    return req('GET', `/beoordelen/open?${q}`)
  },
  rateRequest: (id, sterren) => req('POST', `/beoordelen/${id}/sterren`, { sterren }),
  notEaten: (id) => req('POST', `/beoordelen/${id}/niet-gegeten`),
  getQuickRatings: (persoon) => req('GET', `/beoordelen/snel?persoon=${persoon}`),
  quickRate: (data) => req('POST', '/beoordelen/snel', data),
  hideQuickRating: (persoon, vak, datum) => req('POST', '/beoordelen/snel/verbergen', { persoon, vak, datum }),

  // Kookplan (cook / prep moments)
  getCookPlan: (van, tot) => req('GET', `/kookplan?van=${van}&tot=${tot}`),
  setCookPlanDone: (id, klaar, persoon) => req('POST', `/kookplan/${id}/klaar`, { klaar, persoon }),
  deleteCookPlanItem: (id) => req('DELETE', `/kookplan/${id}`),

  // Weight tracker (Gewicht)
  getWeightOverview: () => req('GET', '/weight/overview'),
  updateWeightProfile: (person, data) => req('PUT', `/weight/profiles/${person}`, data),
  addWeight: (person, data) => req('POST', `/weight/measurements/${person}`, data),
  updateWeight: (id, data) => req('PUT', `/weight/measurements/${id}`, data),
  deleteWeight: (id) => req('DELETE', `/weight/measurements/${id}`),

  // Points (Punten)
  getPointsOverview: (week) => req('GET', `/points/overview?tijdlijn=alles${week ? `&week=${week}` : ''}`),
  addPointEntry: (data) => req('POST', '/points/entries', data),
  deletePointEntry: (id) => req('DELETE', `/points/entries/${id}`),
  addPointActivity: (data) => req('POST', '/points/activities', data),
  updatePointActivity: (id, data) => req('PUT', `/points/activities/${id}`, data),
  deletePointActivity: (id) => req('DELETE', `/points/activities/${id}`),
  updatePointRules: (data) => req('PUT', '/points/rules', data),
  addMilestone: (data) => req('POST', '/points/milestones', data),
  updateMilestone: (id, data) => req('PUT', `/points/milestones/${id}`, data),
  deleteMilestone: (id) => req('DELETE', `/points/milestones/${id}`),
  setMilestoneDone: (id, data) => req('POST', `/points/milestones/${id}/done`, data),
  markMilestoneSeen: (id, person) => req('POST', `/points/milestones/${id}/seen`, { person }),

  // Boodschappen (shopping list, catalog, departments)
  getShoppingList: (van, tot) => req('GET', `/shopping/list${van && tot ? `?van=${van}&tot=${tot}` : ''}`),
  regenerateShoppingList: (listId) => req('POST', `/shopping/lists/${listId}/regenerate`),
  uncheckAllShopping: (listId) => req('POST', `/shopping/lists/${listId}/uncheck-all`),
  addShoppingLine: (listId, data) => req('POST', `/shopping/lists/${listId}/lines`, data),
  updateShoppingLine: (lineId, data) => req('PUT', `/shopping/lines/${lineId}`, data),
  deleteShoppingLine: (lineId) => req('DELETE', `/shopping/lines/${lineId}`),
  // Manual quantity per line: { aangepast, in_huis } (null clears one); reset clears both.
  setShoppingLineQuantity: (lineId, data) => req('PUT', `/shopping/lines/${lineId}`, data),
  resetShoppingLine: (lineId) => req('PUT', `/shopping/lines/${lineId}`, { terugzetten: true }),
  getCatalog: () => req('GET', '/shopping/catalog'),
  updateCatalogItem: (id, data) => req('PUT', `/shopping/catalog/${id}`, data),
  deleteCatalogItem: (id) => req('DELETE', `/shopping/catalog/${id}`),
  addCatalogName: (id, naam) => req('POST', `/shopping/catalog/${id}/names`, { naam }),
  removeCatalogName: (id, key) => req('DELETE', `/shopping/catalog/${id}/names/${encodeURIComponent(key)}`),
  getDepartments: () => req('GET', '/shopping/departments'),
  addDepartment: (naam) => req('POST', '/shopping/departments', { naam }),
  renameDepartment: (id, naam) => req('PUT', `/shopping/departments/${id}`, { naam }),
  deleteDepartment: (id) => req('DELETE', `/shopping/departments/${id}`),
  reorderDepartments: (ids) => req('PUT', '/shopping/departments/order', { ids }),

  // Fitness (schemas, live workout log, history, exercise preferences)
  getFitnessOverview: () => req('GET', '/fitness/overzicht'),
  getFitnessSchema: (person) => req('GET', `/fitness/schema/${person}`),
  startWorkout: (person, workoutId) => req('POST', '/fitness/sessies', { persoon: person, ...(workoutId ? { workout_id: workoutId } : {}) }),
  getWorkout: (id) => req('GET', `/fitness/sessies/${id}`),
  updateWorkoutSet: (setId, data) => req('PUT', `/fitness/sets/${setId}`, data),
  switchExercise: (partId, alternativeId) => req('POST', `/fitness/onderdelen/${partId}/wissel`, { alternatief_id: alternativeId }),
  updateWorkoutPart: (partId, data) => req('PUT', `/fitness/onderdelen/${partId}`, data),
  finishWorkout: (id, force = false) => req('POST', `/fitness/sessies/${id}/afronden`, { toch_opslaan: force }),
  deleteWorkout: (id) => req('DELETE', `/fitness/sessies/${id}`),
  getWorkoutHistory: (person) => req('GET', `/fitness/geschiedenis/${person}`),
  getExerciseDetail: (person, name) => req('GET', `/fitness/oefening/${person}?naam=${encodeURIComponent(name)}`),
  getFitPreferences: () => req('GET', '/fitness/voorkeuren'),
  createFitPreference: (data) => req('POST', '/fitness/voorkeuren', data),
  updateFitPreference: (id, data) => req('PUT', `/fitness/voorkeuren/${id}`, data),
  deleteFitPreference: (id) => req('DELETE', `/fitness/voorkeuren/${id}`),

  // Home page (points, weigh reminder, today, fitness, open shopping lines)
  getHome: () => req('GET', '/home'),

  // Health / version — served at /health directly, not under /api
  getHealth: () => fetch('/health').then(res => res.json()),
}
