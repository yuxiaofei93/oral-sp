import { describe, expect, it } from 'vitest'

import { portalHome, resolvePortal } from './portal'

describe('portal configuration', () => {
  it('uses an explicit production build role before the browser port', () => {
    expect(resolvePortal({
      configuredPortal: 'teacher',
      mode: 'production',
      port: '5173',
    })).toBe('teacher')
    expect(resolvePortal({
      configuredPortal: 'student',
      mode: 'production',
      port: '5174',
    })).toBe('student')
  })

  it('uses port 5174 for the teacher development server', () => {
    expect(resolvePortal({ mode: 'development', port: '5173' })).toBe('student')
    expect(resolvePortal({ mode: 'development', port: '5174' })).toBe('teacher')
  })

  it('switches between development portals with their subdirectory paths', () => {
    const location = { href: 'http://localhost:5174/legacy/path?query=1#section' } as Location

    expect(portalHome('student', location)).toBe('http://localhost:5173/oral-sp/student/')
    expect(portalHome('teacher', location)).toBe('http://localhost:5174/oral-sp/teacher/')
  })

  it('keeps the LAN host when switching between development portal ports', () => {
    const student = { href: 'http://192.168.1.10:5173/oral-sp/student/' } as Location
    const teacher = { href: 'http://192.168.1.10:5174/oral-sp/teacher/' } as Location

    expect(portalHome('teacher', student)).toBe('http://192.168.1.10:5174/oral-sp/teacher/')
    expect(portalHome('student', teacher)).toBe('http://192.168.1.10:5173/oral-sp/student/')
  })
})
