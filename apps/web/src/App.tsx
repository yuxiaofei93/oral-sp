import { useEffect } from 'react'
import { navigate, pageUrl } from './navigation'

import { AuthPanel } from './auth/AuthPanel'
import type { Portal } from './portal'
import { resolvePortal } from './portal'

export function PortalApp({ portal }: { portal: Portal }) {
  const portalCopy = portal === 'student'
    ? {
        title: '口腔问诊训练系统',
      }
    : {
        title: '口腔问诊训练系统管理后台',
      }

  return (
    <main className={`shell shell--portal shell--${portal}`}>
      <header className="portal-header" aria-labelledby="portal-title">
        <svg className="portal-mark" aria-hidden="true" viewBox="0 0 24 24">
          <path d="M5 3H4a1 1 0 0 0-1 1v4a5 5 0 0 0 10 0V4a1 1 0 0 0-1-1h-1M8 13v3a4 4 0 0 0 8 0v-2" />
          <circle cx="18" cy="12" r="2" />
        </svg>
        <h1 id="portal-title">{portalCopy.title}</h1>
      </header>

      <AuthPanel portal={portal} />
    </main>
  )
}

export function App() {
  const portal = resolvePortal({
    configuredPortal: import.meta.env.VITE_PORTAL,
    mode: import.meta.env.MODE,
    port: window.location.port,
    pathname: window.location.pathname,
  })
  useEffect(() => {
    const base = pageUrl(portal)
    if (!window.location.pathname.startsWith(base)) navigate(base, true)
  }, [portal])
  return <PortalApp portal={portal} />
}
