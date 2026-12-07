import { describe, expect, it } from 'vitest'
import { formatReportDate, reportStatusLabel, sexLabel } from './format'

describe('Spanish report presentation', () => {
  it('formats report dates in Ecuador time', () => {
    expect(formatReportDate('2026-01-01T02:30:00Z')).toBe('31 dic 2025')
    expect(formatReportDate('2026-01-01T06:00:00Z')).toBe('1 ene 2026')
  })

  it('uses a Spanish fallback for invalid dates', () => {
    expect(formatReportDate('not-a-date')).toBe('Fecha no disponible')
  })

  it('uses consistent Spanish status and sex labels', () => {
    expect(reportStatusLabel('PUBLISHED')).toBe('Activo')
    expect(reportStatusLabel('CLOSED')).toBe('Cerrado')
    expect(reportStatusLabel('REMOVED')).toBe('Retirado')
    expect(sexLabel('MALE')).toBe('Macho')
    expect(sexLabel('FEMALE')).toBe('Hembra')
    expect(sexLabel('UNKNOWN')).toBe('No identificado')
  })
})
