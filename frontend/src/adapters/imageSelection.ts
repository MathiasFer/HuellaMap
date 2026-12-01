export function createImagePreview(file: File): string {
  return URL.createObjectURL(file)
}

export function releaseImagePreview(url: string): void {
  URL.revokeObjectURL(url)
}
