import type { ReportOrigin } from '../../api'
import { formatReportDate } from '../../format'

function sourceLabel(platform: string): string {
  return platform === 'FACEBOOK' ? 'Facebook' : 'otra página'
}

/** Says where a report comes from and links to the original, which is the only place to contact its author. */
export default function ReportOriginNote({ origin }: { origin: ReportOrigin }) {
  const sources = origin.sources.filter((source) => source.url.startsWith('https://'))
  if (!origin.external && sources.length === 0) return null
  return (
    <section className="message message-info" aria-label="Origen del reporte">
      <p>
        {origin.external
          ? 'Este reporte viene de una publicación externa. HuellaMap no lo verificó: para contactar, usa la publicación original.'
          : 'Este caso también se publicó fuera de HuellaMap.'}
      </p>
      <ul>
        {sources.map((source) => (
          <li key={source.url}>
            <a href={source.url} target="_blank" rel="noopener noreferrer nofollow">
              Ver en {sourceLabel(source.platform)}{source.name ? ` (${source.name})` : ''}
            </a>
            {' · '}{formatReportDate(source.publishedAt)}
          </li>
        ))}
      </ul>
    </section>
  )
}
