import { describe, expect, it } from 'vitest'
import { getSafeReturnTo } from './returnDestination'

describe('getSafeReturnTo', () => {
  const origin = 'https://huellamap.example'

  it('preserves a local path, query, and fragment', () => {
    expect(getSafeReturnTo('/dashboard?filter=mine#reports', origin))
      .toBe('/dashboard?filter=mine#reports')
  })

  it.each([
    'https://attacker.example/path',
    '//attacker.example/path',
    '/login?returnTo=/dashboard',
    '/oidc/callback',
  ])('rejects unsafe return destination %s', (destination) => {
    expect(getSafeReturnTo(destination, origin)).toBeUndefined()
  })
})
