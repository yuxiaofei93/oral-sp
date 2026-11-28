import { useEffect } from 'react'
import { navigate, PageLink, PageNotFound, pageUrl, usePagePath } from '../navigation'
import { ClassManagement } from './ClassManagement'
import { PatientPromptTemplateEditor } from './PatientPromptTemplateEditor'
import { StudentManagement } from './StudentManagement'
import { TeacherAssignments } from './TeacherAssignments'
import { TeacherCases } from './TeacherCases'

export function TeacherWorkspace({ isAdministrator = false }: { isAdministrator?: boolean }) {
  const path = usePagePath('teacher')
  const tab = path.split('/')[0] || 'cases'
  useEffect(() => {
    if (!path || ['login', 'forgot-password'].includes(path)) navigate(pageUrl('teacher', 'cases'), true)
  }, [path])
  const pages = [
    ['cases', '病例库'], ['assignments', '问诊任务'],
    ...(isAdministrator ? [['students', '学员管理']] : []),
    ['classes', '班级管理'], ['settings', '系统设置'],
  ]
  return (
    <div className="teacher-area">
      <nav className="teacher-tabs" aria-label="教师工作区">
        <span className="navigation-label">教学管理</span>
        {pages.map(([key, label]) => <PageLink key={key} href={pageUrl('teacher', key)} className={tab === key ? 'is-active' : ''} aria-current={tab === key ? 'page' : undefined}>{label}</PageLink>)}
      </nav>
      <div className="teacher-content">
        {tab === 'cases' ? <TeacherCases />
          : tab === 'assignments' ? <TeacherAssignments />
          : /^students(?:\/[^/]+)?$/.test(path) && isAdministrator ? <StudentManagement />
          : path === 'classes' ? <ClassManagement />
          : path === 'settings' ? <PatientPromptTemplateEditor />
          : <PageNotFound portal="teacher" />}
      </div>
    </div>
  )
}
