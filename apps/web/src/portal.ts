export type Portal = 'student' | 'teacher'

const DEFAULT_STUDENT_PORT = '5173'
const DEFAULT_TEACHER_PORT = '5174'

export function resolvePortal({
  configuredPortal,
  mode,
  port,
  pathname = '',
}: {
  configuredPortal?: string
  mode?: string
  port: string
  pathname?: string
}): Portal {
  if (configuredPortal === 'student' || configuredPortal === 'teacher') {
    return configuredPortal
  }
  if (pathname.startsWith('/oral-sp/teacher')) return 'teacher'
  if (pathname.startsWith('/oral-sp/student')) return 'student'
  if (mode === 'teacher' || port === DEFAULT_TEACHER_PORT) return 'teacher'
  return 'student'
}

function normalizedPortalUrl(value: string | undefined): string | null {
  const origin = value?.trim().replace(/\/+$/, '')
  return origin ? `${origin}/` : null
}

export function portalHome(portal: Portal, location: Location = window.location): string {
  const configuredUrl = normalizedPortalUrl(
    portal === 'student'
      ? import.meta.env.VITE_STUDENT_PORTAL_URL
      : import.meta.env.VITE_TEACHER_PORTAL_URL,
  )
  if (configuredUrl) return configuredUrl

  const url = new URL(location.href)
  url.pathname = `/oral-sp/${portal}/`
  url.search = ''
  url.hash = ''
  const isLocalHost = ['localhost', '127.0.0.1'].includes(url.hostname)
  const isDevPortal = import.meta.env.DEV && [DEFAULT_STUDENT_PORT, DEFAULT_TEACHER_PORT].includes(url.port)
  if (isLocalHost || isDevPortal) {
    url.port = portal === 'student' ? DEFAULT_STUDENT_PORT : DEFAULT_TEACHER_PORT
  }
  return url.toString()
}
