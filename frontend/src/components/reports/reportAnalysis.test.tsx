// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { analyzeImage, ApiError, createReport, type ImageAnalysis } from '../../api'
import { ReportEditor } from './ReportForms'

vi.mock('../../api', async (importOriginal) => ({
  ...await importOriginal<typeof import('../../api')>(),
  analyzeImage: vi.fn(),
  createReport: vi.fn(),
}))
vi.mock('../../adapters/imageSelection', () => ({
  createImagePreview: vi.fn(() => 'blob:test-photo'),
  releaseImagePreview: vi.fn(),
}))
vi.mock('../location/PetLocationPicker', () => ({ default: () => null }))

const suggestions: ImageAnalysis = {
  animalPresent: true, species: 'CAT', sex: 'UNKNOWN', ageRange: null, breed: 'Siamés', size: 'Mediano',
  colors: ['blanco'], description: 'Gato con pelaje blanco.', confidence: 0.85, humanReviewRequired: true,
}

function setup() {
  const editor = render(<ReportEditor report={null} onCancel={vi.fn()} onSaved={vi.fn()} />)
  const input = editor.container.querySelector<HTMLInputElement>('input[type=file]')!
  const select = (name: string) => fireEvent.change(input, {
    target: { files: [new File(['fixture'], name, { type: 'image/png' })] },
  })
  return select
}

function change(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}

describe('optional report image analysis', () => {
  beforeEach(() => vi.resetAllMocks())
  afterEach(cleanup)

  it('requires explicit action, coalesces repeated clicks and fills only empty fields', async () => {
    let resolve!: (value: ImageAnalysis) => void
    vi.mocked(analyzeImage).mockImplementation(() => new Promise((done) => { resolve = done }))
    const select = setup()
    change('Especie', 'DOG')
    change('Descripción', 'Texto escrito por el usuario.')
    change('Raza (opcional)', 'Mestizo')
    select('first.png')
    expect(analyzeImage).not.toHaveBeenCalled()
    expect(screen.getByText(/proveedor externo de IA/)).toBeTruthy()
    const button = screen.getByRole('button', { name: 'Analizar fotografía con IA' })
    fireEvent.click(button)
    fireEvent.click(button)
    expect(analyzeImage).toHaveBeenCalledTimes(1)
    expect((screen.getByRole('button', { name: 'Publicar reporte' }) as HTMLButtonElement).disabled).toBe(false)
    await act(() => resolve(suggestions))
    expect((screen.getByLabelText('Especie') as HTMLSelectElement).value).toBe('DOG')
    expect((screen.getByLabelText('Descripción') as HTMLTextAreaElement).value).toBe('Texto escrito por el usuario.')
    expect((screen.getByLabelText('Tamaño') as HTMLInputElement).value).toBe('Mediano')
    expect((screen.getByLabelText('Raza (opcional)') as HTMLInputElement).value).toBe('Mestizo')
    expect(screen.queryByRole('button', { name: 'Usar raza sugerida' })).toBeNull()
    expect((screen.getByRole('checkbox', { name: /visible públicamente/ }) as HTMLInputElement).checked).toBe(false)
  })

  it('requires a separate action to copy an AI breed suggestion into an empty field', async () => {
    vi.mocked(analyzeImage).mockResolvedValueOnce(suggestions)
    const select = setup()
    select('cat.png')
    fireEvent.click(screen.getByRole('button', { name: 'Analizar fotografía con IA' }))
    const apply = await screen.findByRole('button', { name: 'Usar raza sugerida' })
    expect((screen.getByLabelText('Raza (opcional)') as HTMLInputElement).value).toBe('')
    fireEvent.click(apply)
    expect((screen.getByLabelText('Raza (opcional)') as HTMLInputElement).value).toBe('Siamés')
  })

  it('aborts an old image analysis and ignores its late result', async () => {
    let completeOld!: (value: ImageAnalysis) => void
    vi.mocked(analyzeImage).mockImplementationOnce(() => new Promise((done) => { completeOld = done }))
    vi.mocked(analyzeImage).mockResolvedValueOnce({ ...suggestions, description: 'Fotografía actual.' })
    const select = setup()
    const analyze = () => fireEvent.click(screen.getByRole('button', { name: 'Analizar fotografía con IA' }))
    select('old.png')
    analyze()
    const oldSignal = vi.mocked(analyzeImage).mock.calls[0][1]
    select('new.png')
    expect(oldSignal?.aborted).toBe(true)
    analyze()
    await waitFor(() => expect((screen.getByLabelText('Descripción') as HTMLTextAreaElement).value).toBe('Fotografía actual.'))
    await act(() => completeOld({ ...suggestions, description: 'Respuesta obsoleta.' }))
    expect((screen.getByLabelText('Descripción') as HTMLTextAreaElement).value).toBe('Fotografía actual.')
  })

  it('preserves manual values and presents only a safe failure message', async () => {
    vi.mocked(analyzeImage).mockRejectedValueOnce(new ApiError(503, 'Technical response from the provider'))
    vi.mocked(createReport).mockResolvedValueOnce({ id: 'created' } as never)
    const select = setup()
    select('private.png')
    change('Tamaño', 'Pequeño')
    change('Edad aproximada', 'Adulto')
    change('Colores (separados por coma)', 'negro')
    change('Descripción', 'Información manual.')
    fireEvent.click(screen.getByRole('button', { name: 'Analizar fotografía con IA' }))
    await screen.findByText(/Puedes completar el reporte manualmente/)
    expect(screen.queryByText(/Technical response/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Publicar reporte' }))
    await waitFor(() => expect(createReport).toHaveBeenCalledWith(
      expect.objectContaining({ description: 'Información manual.', publishImage: false }),
      expect.objectContaining({ name: 'private.png' }),
    ))
  })

  it('does not apply suggestions when the photo contains no animal', async () => {
    vi.mocked(analyzeImage).mockResolvedValueOnce({
      ...suggestions, animalPresent: false, species: 'UNKNOWN', breed: null, size: null, colors: [],
      description: null, confidence: 0,
    })
    const select = setup()
    select('empty.png')
    fireEvent.click(screen.getByRole('button', { name: 'Analizar fotografía con IA' }))
    await screen.findByText(/No se identificó un animal/)
    expect((screen.getByLabelText('Descripción') as HTMLTextAreaElement).value).toBe('')
  })
})
