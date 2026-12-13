import { Link } from 'react-router-dom'
import { useAuth } from '../auth/useAuth'
import ReportFeed from '../components/reports/ReportFeed'

export default function LandingPage() {
  const { user } = useAuth()
  return (
    <>
      <section className="hero">
        <div className="hero-copy">
          <p className="eyebrow">CUIDAMOS A QUIENES NOS ACOMPAÑAN</p>
          <h1>Una huella puede<br /><span>volver a casa.</span></h1>
          <p className="hero-intro">Ayúdanos a reunir mascotas con sus familias y a encontrarles un hogar lleno de cariño.</p>
          <div className="hero-actions">
            <Link className="button button-primary" to="/reports">
              Explorar reportes <span aria-hidden="true">→</span>
            </Link>
            <Link
              className="button button-light"
              to={user ? '/dashboard' : '/login'}
              state={user ? { createReport: true } : { returnTo: '/dashboard', createReport: true }}
            >
              Publicar un reporte
            </Link>
          </div>
        </div>
        <div className="hero-art" aria-label="Ilustración de una mascota" role="img">
          <span className="sun-shape" />
          <span className="paw paw-one">✦</span>
          <span className="pet-face"><span className="ear ear-left" /><span className="ear ear-right" /><span className="eyes"><i /><i /></span><span className="muzzle"><i /></span></span>
          <span className="hero-caption">Juntos, cada encuentro cuenta.</span>
        </div>
      </section>
      <section className="how-it-works content-section" aria-labelledby="how-it-works-title">
        <p className="eyebrow">ASÍ FUNCIONA</p>
        <h2 id="how-it-works-title">Una comunidad que ayuda</h2>
        <div className="steps-grid">
          <article className="step-card">
            <span className="step-number">01</span>
            <h3>Comparte los detalles</h3>
            <p>Publica la información que conoces sobre una mascota perdida, encontrada o en adopción.</p>
          </article>
          <article className="step-card">
            <span className="step-number">02</span>
            <h3>Explora los reportes</h3>
            <p>Consulta los reportes públicos y sus datos para reconocer a una mascota.</p>
          </article>
          <article className="step-card">
            <span className="step-number">03</span>
            <h3>Mantén el reporte al día</h3>
            <p>Si publicaste un reporte, puedes actualizarlo o cerrarlo desde tu cuenta.</p>
          </article>
        </div>
      </section>
      <ReportFeed compact />
    </>
  )
}
