import { useEffect } from 'react'
import { navigate, PageLink, PageNotFound, pageUrl, usePagePath } from '../navigation'
import { ClassManagement } from './ClassManagement'
import { PatientPromptTemplateEditor } from './PatientPromptTemplateEditor'
import { StudentManagement } from './StudentManagement'
import { TeacherAssignments } from './TeacherAssignments'
import { TeacherCases } from './TeacherCases'

const navigationItems = [
  { key: 'cases', label: '病例库', icon: 'M3 7V5h6l2 2h10v12H3z M3 10h18' },
  { key: 'assignments', label: '问诊任务', icon: 'M8 5H5v16h14V5h-3 M8 3h8v4H8z M8 11h8 M8 15h8' },
  { key: 'students', label: '学生管理', icon: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M23 21v-2a4 4 0 0 0-4-4 M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0z M17 3a4 4 0 0 1 0 8' },
  { key: 'classes', label: '班级管理', icon: 'm2 9 10-5 10 5-10 5z M6 11v5c3 3 9 3 12 0v-5 M22 9v6' },
  { key: 'settings', label: '系统设置', icon: 'M10 2h4l1 3 3-1 3 3-1 3 2 1v3l-3 1 1 3-3 3-3-1-1 2h-3l-1-3-3 1-3-3 1-3-2-1v-3l3-1-1-3 3-3 3 1z M15 12a3 3 0 1 0-6 0 3 3 0 0 0 6 0z' },
]

export function TeacherWorkspace({ isAdministrator = false }: { isAdministrator?: boolean }) {
  const path = usePagePath('teacher')
  const tab = path.split('/')[0] || 'cases'
  useEffect(() => {
    if (!path || ['login', 'forgot-password'].includes(path)) navigate(pageUrl('teacher', 'cases'), true)
  }, [path])
  const pages = navigationItems.filter(({ key }) => key !== 'students' || isAdministrator)
  return (
    <div className="teacher-area">
      <nav className="teacher-tabs" aria-label="教师工作区">
        {pages.map(({ key, label, icon }) => (
          <PageLink key={key} href={pageUrl('teacher', key)} className={tab === key ? 'is-active' : ''} aria-current={tab === key ? 'page' : undefined}>
            <svg aria-hidden="true" viewBox="0 0 24 24"><path d={icon} /></svg>
            {key === 'classes' && !isAdministrator ? '我的班级' : label}
          </PageLink>
        ))}
      </nav>
      <div className="teacher-content">
        {tab === 'cases' ? <TeacherCases />
          : tab === 'assignments' ? <TeacherAssignments />
          : /^students(?:\/[^/]+)?$/.test(path) && isAdministrator ? <StudentManagement />
          : path === 'classes' ? <ClassManagement isAdministrator={isAdministrator} />
          : path === 'settings' ? <PatientPromptTemplateEditor />
          : <PageNotFound portal="teacher" />}
      </div>
    </div>
  )
}
