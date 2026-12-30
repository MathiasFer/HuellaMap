// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import ReportOriginNote from './ReportOriginNote'

const source = { platform: 'FACEBOOK', url: 'https://www.facebook.com/groups/ejemplo/posts/1', name: 'Mascotas', publishedAt: '2026-12-28T12:00:00Z' }

afterEach(cleanup)

describe('origin of a report', () => {
  it('names the source of an external report and links to the original', () => {
    render(<ReportOriginNote origin={{ external: true, sources: [source] }} />)
    expect(screen.getByText(/para contactar, usa la publicación original/)).toBeTruthy()
    const link = screen.getByRole('link', { name: 'Ver en Facebook (Mascotas)' })
    expect(link.getAttribute('href')).toBe(source.url)
    expect(link.getAttribute('rel')).toContain('noopener')
  })

  it('does not say that the report of a person is external', () => {
    render(<ReportOriginNote origin={{ external: false, sources: [source] }} />)
    expect(screen.queryByText(/viene de una publicación externa/)).toBeNull()
    expect(screen.getByText(/también se publicó fuera/)).toBeTruthy()
  })

  it('never links to an address that is not HTTPS', () => {
    render(<ReportOriginNote origin={{ external: true, sources: [{ ...source, url: 'javascript:alert(1)' }] }} />)
    expect(screen.queryByRole('link')).toBeNull()
  })
})
