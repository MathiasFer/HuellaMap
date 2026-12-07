import type { ReportPayload, ReportType } from '../../api'

export const PHOTO_PUBLICATION_CONSENT_LABEL =
  'Autorizo que la fotografía sea visible públicamente en HuellaMap.'

export function buildCreateReportPayload(
  payload: ReportPayload,
  type: ReportType,
  file: File | null,
  publishImage: boolean,
): ReportPayload {
  return {
    ...payload,
    type,
    publishImage: Boolean(file && publishImage),
  }
}
