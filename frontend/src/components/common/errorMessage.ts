export function errorMessage(cause: unknown): string {
  return cause instanceof Error ? cause.message : 'No se pudo completar la acción. Inténtalo nuevamente.'
}
