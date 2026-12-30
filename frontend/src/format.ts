import type { ReportStatus, Sex } from './api'

const ECUADOR_TIME_ZONE = 'America/Guayaquil'
const reportDateFormatter = new Intl.DateTimeFormat('es-EC', {
  dateStyle: 'medium',
  timeZone: ECUADOR_TIME_ZONE,
})

export function formatReportDate(value: string): string {
  const date = new Date(value)
  if (!Number.isFinite(date.getTime())) return 'Fecha no disponible'
  return reportDateFormatter.format(date)
}

const dateTimeFormatter = new Intl.DateTimeFormat('es-EC', {
  dateStyle: 'medium',
  timeStyle: 'short',
  timeZone: ECUADOR_TIME_ZONE,
})

export function formatDateTime(value: string): string {
  const date = new Date(value)
  return Number.isFinite(date.getTime()) ? dateTimeFormatter.format(date) : 'Fecha no disponible'
}

export function reportStatusLabel(status: ReportStatus): string {
  if (status === 'PUBLISHED') return 'Activo'
  if (status === 'CLOSED') return 'Cerrado'
  return 'Retirado'
}

export function sexLabel(sex: Sex): string {
  if (sex === 'MALE') return 'Macho'
  if (sex === 'FEMALE') return 'Hembra'
  return 'No identificado'
}
