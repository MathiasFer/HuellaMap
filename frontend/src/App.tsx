import { useRoutes } from 'react-router-dom'
import { AuthProvider } from './auth/AuthProvider'
import { appRoutes } from './appRoutes'
import './App.css'

export default function App() {
  return (
    <AuthProvider>
      <RouteView />
    </AuthProvider>
  )
}

function RouteView() {
  return useRoutes(appRoutes)
}
