import { reportTypeLabel, speciesLabel, type AnalyticsGranularity, type ReportType, type Species } from '../api'

/** Shown wherever the service withheld a value for privacy. Never rendered as zero. */
export const WITHHELD_LABEL = 'Reservado'
export const WITHHELD_HELP = 'Cifra reservada para proteger la privacidad: describe muy pocos reportes o permitiría deducir otra cifra reservada.'

const integer = new Intl.NumberFormat('es-EC', { maximumFractionDigits: 0 })
const decimal = new Intl.NumberFormat('es-EC', { maximumFractionDigits: 1 })
const MONTHS = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre']
const SHORT_MONTHS = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic']

export function isWithheld(value: number | null | undefined): value is null | undefined {
  return value === null || value === undefined || !Number.isFinite(value)
}

export function formatCount(value: number | null | undefined): string {
  return isWithheld(value) ? WITHHELD_LABEL : integer.format(value)
}

/** rate is a fraction between 0 and 1. */
export function formatRate(rate: number | null | undefined): string {
  return isWithheld(rate) ? WITHHELD_LABEL : `${decimal.format(rate * 100)} %`
}

/** percentage is already between 0 and 100. */
export function formatPercentage(percentage: number | null | undefined): string {
  return isWithheld(percentage) ? WITHHELD_LABEL : `${decimal.format(percentage)} %`
}

export function formatHours(hours: number | null | undefined): string {
  if (isWithheld(hours)) return 'Sin dato'
  if (hours < 48) return `${decimal.format(hours)} h`
  return `${decimal.format(hours / 24)} días`
}

function dateParts(isoDate: string): [number, number, number] | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoDate)
  return match ? [Number(match[1]), Number(match[2]), Number(match[3])] : null
}

/** "1 de enero de 2026", read from the date string itself, not shifted by the browser zone. */
export function formatLongDate(isoDate: string): string {
  const parts = dateParts(isoDate)
  if (!parts) return isoDate
  const [year, month, day] = parts
  return `${day} de ${MONTHS[month - 1]} de ${year}`
}

export function formatPeriod(periodStart: string, granularity: AnalyticsGranularity): string {
  const parts = dateParts(periodStart)
  if (!parts) return periodStart
  const [year, month, day] = parts
  if (granularity === 'MONTH') return `${SHORT_MONTHS[month - 1]} ${year}`
  return `${day} ${SHORT_MONTHS[month - 1]}`
}

export function periodTitle(periodStart: string, granularity: AnalyticsGranularity): string {
  if (granularity === 'MONTH') {
    const parts = dateParts(periodStart)
    return parts ? `${MONTHS[parts[1] - 1]} de ${parts[0]}` : periodStart
  }
  if (granularity === 'WEEK') return `Semana del ${formatLongDate(periodStart)}`
  return formatLongDate(periodStart)
}

export function granularityLabel(granularity: AnalyticsGranularity): string {
  return { DAY: 'Día', WEEK: 'Semana', MONTH: 'Mes' }[granularity]
}

const STATUS_LABELS: Record<string, string> = {
  ACTIVE: 'Vigentes',
  EXPIRED_WITHOUT_CLOSURE: 'Vencidos sin cierre',
  VALIDITY_UNKNOWN: 'Vigencia desconocida',
  CLOSED: 'Cerrados',
}

const CLOSURE_LABELS: Record<string, string> = {
  REUNITED: 'Reencuentro',
  ADOPTED: 'Adopción',
  EXPIRED: 'Vencimiento',
  UNKNOWN: 'Motivo no indicado',
}

export function closureReasonLabel(reason: string): string {
  return CLOSURE_LABELS[reason] ?? reason
}

export function dimensionTitle(dimension: string): string {
  return {
    TYPE: 'Por tipo de reporte',
    SPECIES: 'Por especie',
    SEX: 'Por sexo',
    SIZE: 'Por tamaño',
    AGE: 'Por edad',
    LOCALITY: 'Por localidad',
    STATUS: 'Por estado actual',
    CLOSURE_REASON: 'Por motivo de cierre',
  }[dimension] ?? dimension
}

export function bucketLabel(dimension: string, key: string): string {
  if (key === 'UNKNOWN') return 'Sin dato'
  if (key === 'OTHER_LOCALITIES') return 'Otras localidades'
  if (dimension === 'TYPE') return reportTypeLabel(key as ReportType)
  if (dimension === 'SPECIES') return speciesLabel(key as Species)
  if (dimension === 'STATUS') return STATUS_LABELS[key] ?? key
  if (dimension === 'CLOSURE_REASON') return closureReasonLabel(key)
  return key
}
