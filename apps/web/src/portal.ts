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

function normalizedOrigin(value: string | undefined): string | null {
  const origin = value?.trim().replace(/\/+$/, '')
  return origin ? `${origin}/` : null
}

export function portalHome(portal: Portal, location: Location = window.location): string {
  const configuredOrigin = normalizedOrigin(
    portal === 'student'
      ? import.meta.env.VITE_STUDENT_ORIGIN
      : import.meta.env.VITE_TEACHER_ORIGIN,
  )
  if (configuredOrigin) return configuredOrigin

  const url = new URL(location.href)
  url.pathname = `/oral-sp/${portal}/`
  url.search = ''
  url.hash = ''
  if (['localhost', '127.0.0.1'].includes(url.hostname)) {
    url.port = portal === 'student' ? DEFAULT_STUDENT_PORT : DEFAULT_TEACHER_PORT
  }
  return url.toString()
}
