/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_PORTAL?: 'student' | 'teacher'
  readonly VITE_STUDENT_PORTAL_URL?: string
  readonly VITE_TEACHER_PORTAL_URL?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}
