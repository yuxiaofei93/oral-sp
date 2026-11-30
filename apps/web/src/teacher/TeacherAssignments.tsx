import { FormEvent, useEffect, useState } from 'react'

import {
  ApiError,
  AssignmentOptions,
  TeacherAssignment,
  closeTeacherAssignment,
  createTeacherAssignment,
  getAssignmentOptions,
  listTeacherAssignments,
  releaseTeacherAssignmentFeedback,
} from '../api/client'
import { navigate, PageLink, PageNotFound, pageUrl, usePagePath } from '../navigation'
import { TeacherResponses } from './TeacherResponses'

function datetimeLocal(date: Date) {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000)
  return local.toISOString().slice(0, 16)
}

export function TeacherAssignments() {
  const path = usePagePath('teacher')
  const assignmentId = /^assignments\/([^/]+)\/responses(?:\/[^/]+)?$/.exec(path)?.[1]
  const [assignments, setAssignments] = useState<TeacherAssignment[]>([])
  const [options, setOptions] = useState<AssignmentOptions>({ case_versions: [], class_groups: [] })
  const creating = path === 'assignments/new'
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const reviewing = assignments.find((item) => item.id === assignmentId)

  async function loadData() {
    setLoading(true)
    setError('')
    try {
      const [nextAssignments, nextOptions] = await Promise.all([
        listTeacherAssignments(),
        getAssignmentOptions(),
      ])
      setAssignments(nextAssignments)
      setOptions(nextOptions)
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '问诊任务加载失败。')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadData()
  }, [])

  const availableClasses = options.class_groups.filter((item) => item.student_count > 0)
  const defaultOpen = datetimeLocal(new Date())
  const defaultDeadline = datetimeLocal(new Date(Date.now() + 7 * 24 * 60 * 60 * 1000))

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = new FormData(form)
    setLoading(true)
    setError('')
    setMessage('')
    try {
      await createTeacherAssignment({
        title: String(data.get('title') ?? ''),
        case_version_id: String(data.get('case_version_id') ?? ''),
        class_group_id: String(data.get('class_group_id') ?? ''),
        duration_minutes: Number(data.get('duration_minutes')),
        opens_at: new Date(String(data.get('opens_at'))).toISOString(),
        deadline_at: new Date(String(data.get('deadline_at'))).toISOString(),
      })
      form.reset()
      navigate(pageUrl('teacher', 'assignments'), true)
      setMessage('问诊任务已发布，名单已生成不可变快照。')
      await loadData()
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '任务发布失败。')
    } finally {
      setLoading(false)
    }
  }

  async function closeAssignment(assignment: TeacherAssignment) {
    if (!globalThis.confirm('结束任务后，仍在练习的学员会立即标记为超时。确定结束任务吗？')) return
    setLoading(true)
    setError('')
    try {
      await closeTeacherAssignment(assignment.id)
      setMessage('任务已结束。确认无误后可以统一发布反馈。')
      await loadData()
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '结束任务失败。')
    } finally {
      setLoading(false)
    }
  }

  async function releaseFeedback(assignment: TeacherAssignment) {
    if (!globalThis.confirm('发布后学员将看到成绩、评语和标准答案，教师复核也会冻结。确定统一发布反馈吗？')) return
    setLoading(true)
    setError('')
    try {
      await releaseTeacherAssignmentFeedback(assignment.id)
      setMessage('反馈已统一发布。')
      await loadData()
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '反馈发布失败。')
    } finally {
      setLoading(false)
    }
  }

  if (reviewing) {
    return (
      <TeacherResponses
        assignment={reviewing}
        onClose={() => {
          navigate(pageUrl('teacher', 'assignments'))
          void loadData()
        }}
      />
    )
  }

  if (assignmentId) return <section className="teacher-workspace"><PageLink href={pageUrl('teacher', 'assignments')}>← 返回问诊任务</PageLink><p>{loading ? '正在加载任务…' : error || '任务不存在或无权访问。'}</p></section>
  if (path && !['assignments', 'assignments/new'].includes(path)) return <PageNotFound portal="teacher" />

  return (
    <section className="teacher-workspace" aria-labelledby="teacher-assignments-title">
      <header className="workspace-header">
        <div>
          <h2 id="teacher-assignments-title">{creating ? '发布问诊任务' : '问诊任务'}</h2>
        </div>
        <button className={creating ? 'button button--secondary' : 'button'} type="button" onClick={() => navigate(pageUrl('teacher', creating ? 'assignments' : 'assignments/new'))}>
          {creating ? '取消发布' : '发布新任务'}
        </button>
      </header>

      {creating && (
        <form className="assignment-form" onSubmit={handleCreate}>
          <fieldset>
            <legend>任务信息</legend>
            <label>任务名称<input name="title" placeholder="牙周问诊练习（一）" required /></label>
            <label>病例版本
              <select name="case_version_id" required>
                <option value="">请选择已发布病例</option>
                {options.case_versions.map((item) => <option key={item.id} value={item.id}>{item.case_code} · {item.title} · v{item.version_number}</option>)}
              </select>
            </label>
            <label>班级
              <select name="class_group_id" required>
                <option value="">请选择有学员的班级</option>
                {availableClasses.map((item) => <option key={item.id} value={item.id}>{item.class_name}</option>)}
              </select>
            </label>
          </fieldset>
          <fieldset>
            <legend>时间安排</legend>
            <label>整场限时（分钟）<input name="duration_minutes" type="number" min="1" max="240" defaultValue="20" required /></label>
            <label>开放时间<input name="opens_at" type="datetime-local" defaultValue={defaultOpen} required /></label>
            <label>最晚截止时间<input name="deadline_at" type="datetime-local" defaultValue={defaultDeadline} required /></label>
          </fieldset>
          <div className="assignment-form__footer">
            <button className="button" type="submit" disabled={loading || options.case_versions.length === 0 || availableClasses.length === 0}>确认发布任务</button>
            {options.case_versions.length === 0 && <p className="section-help">请先在病例库完成至少一个病例版本发布。</p>}
            {availableClasses.length === 0 && <p className="section-help">请先创建班级并添加至少一名已注册学员。</p>}
          </div>
        </form>
      )}

      {error && <p className="form-error">{error}</p>}
      {message && <p className="form-success">{message}</p>}
      {!creating && assignments.length === 0 && !error && <p className="empty-state">{loading ? '正在加载问诊任务…' : '还没有问诊任务。'}</p>}

      {!creating && assignments.length > 0 && <div className="exam-list">
        {assignments.map((assignment) => {
          const progress = [
            { key: 'submitted', label: '已提交', count: assignment.submitted_count },
            { key: 'active', label: '练习中', count: assignment.active_count },
            { key: 'not-started', label: '未开始', count: assignment.not_started_count },
            { key: 'expired', label: '已超时', count: assignment.expired_count },
          ]
          return (
            <article key={assignment.id}>
              <header className="exam-list__header">
                <div>
                  <h3>{assignment.title}</h3>
                  <p>{assignment.class_name} · {assignment.case_title} v{assignment.case_version_number} · 限时 {assignment.duration_minutes} 分钟</p>
                </div>
                <span className={`task-state task-state--${assignment.status}`}>{assignment.status === 'open' ? '进行中' : assignment.feedback_released_at ? '已发布反馈' : '已结束'}</span>
              </header>
              <div className="exam-list__progress">
                <h4>练习进度 <span>共 {assignment.student_count} 人</span></h4>
                {assignment.student_count > 0 && (
                  <div className="assignment-progress-bar" aria-hidden="true">
                    {progress.filter(({ count }) => count > 0).map(({ key, count }) => (
                      <span key={key} className={`assignment-progress--${key}`} style={{ flexGrow: count }} />
                    ))}
                  </div>
                )}
                <dl className="assignment-progress-legend">
                  {progress.map(({ key, label, count }) => (
                    <div key={key} className={`assignment-progress--${key}`}>
                      <dt>{label}</dt><dd>{count}</dd>
                    </div>
                  ))}
                </dl>
              </div>
              <footer className="exam-list__footer">
                <div className="exam-list__dates">
                  <time dateTime={assignment.created_at}>发布于 {new Date(assignment.created_at).toLocaleString('zh-CN')}</time>
                  <time dateTime={assignment.deadline_at}>截止于 {new Date(assignment.deadline_at).toLocaleString('zh-CN')}</time>
                </div>
                <div className="exam-list__actions">
                  <PageLink className="button button--link" href={pageUrl('teacher', `assignments/${assignment.id}/responses`)}>查看练习记录</PageLink>
                  {assignment.status === 'open' && <button className="button button--secondary" type="button" disabled={loading} onClick={() => closeAssignment(assignment)}>结束任务</button>}
                  {assignment.status === 'closed' && !assignment.feedback_released_at && <button className="button button--secondary" type="button" disabled={loading} onClick={() => releaseFeedback(assignment)}>发布反馈</button>}
                </div>
              </footer>
            </article>
          )
        })}
      </div>}
    </section>
  )
}
