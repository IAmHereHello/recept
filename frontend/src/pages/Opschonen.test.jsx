import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { vi } from 'vitest'
import { Opschonen } from './Opschonen'
import { api } from '../lib/api'

vi.mock('../lib/api', () => ({ api: {
  getVriezerMigratie: vi.fn(), runVriezerMigratie: vi.fn(),
  getCatalogusOpschonen: vi.fn(), runCatalogusOpschonen: vi.fn(),
} }))

const voorstel = { uitleg: 'uitleg', vandaag: '2026-12-06', recepten: [{
  recept_id: 7, recept: 'Bami (uit de vriezer)', naam: 'Bami', echt_recept: { id: 3, titel: 'Bami' }, andere_kandidaten: [],
  bestaand_vriezeritem: null, voorstel_item: { porties: 2.5, ingevroren: '2026-12-06' },
  geplande_vakken: [{ datum: '2026-12-08', vak: 'diner' }], geplande_persoonsvakken: [], herinneringen: [],
  beoordelingen: 2, vakken_in_het_verleden: 1, let_op: 'controleer' }] }
const catalogus = { uitleg: 'u', ah_koppelen: [{ id: 1, naam: 'kipfilet', gebruik: 5 }], samenvoegen: [
  { groep: 'suiker', doel: { id: 1, naam: 'suiker', gebruik: 3 }, samenvoegen: [{ id: 2, naam: 'Zucker', gebruik: 1 }] }] }

test('nothing runs until confirmed, then sends the chosen items', async () => {
  api.getVriezerMigratie.mockResolvedValue(voorstel)
  api.getCatalogusOpschonen.mockResolvedValue(catalogus)
  api.runVriezerMigratie.mockResolvedValue({ ok: true, backup: 'b.db', fouten: [], gedaan: [] })
  render(<MemoryRouter><Opschonen /></MemoryRouter>)
  fireEvent.click(await screen.findByLabelText('Bami (uit de vriezer) omzetten'))
  fireEvent.click(screen.getByText('Geselecteerde omzetten (1)'))
  expect(api.runVriezerMigratie).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Ja, omzetten'))
  await waitFor(() => expect(api.runVriezerMigratie).toHaveBeenCalledWith(
    [{ recept_id: 7, porties: '2.5', ingevroren: '2026-12-06', echt_recept_id: 3 }]))
  expect(await screen.findByText(/Backup: b.db/)).toBeInTheDocument()
})

test('catalog merge sends doel and samenvoegen ids', async () => {
  api.getVriezerMigratie.mockResolvedValue({ ...voorstel, recepten: [] })
  api.getCatalogusOpschonen.mockResolvedValue(catalogus)
  api.runCatalogusOpschonen.mockResolvedValue({ ok: true, backup: 'c.db', fouten: [], gedaan: [] })
  render(<MemoryRouter><Opschonen /></MemoryRouter>)
  fireEvent.click(await screen.findByLabelText('suiker samenvoegen'))
  fireEvent.click(screen.getByText('Geselecteerde samenvoegen (1)'))
  fireEvent.click(screen.getByText('Ja, samenvoegen'))
  await waitFor(() => expect(api.runCatalogusOpschonen).toHaveBeenCalledWith([{ doel: 1, samenvoegen: [2] }]))
  expect(screen.getByText('kipfilet')).toBeInTheDocument()
})
