import { useEffect, useRef, useState } from 'react'

import {
  ApiError,
  CaseDraft,
  CaseSummary,
  createTeacherCase,
  getCaseDraft,
  listTeacherCases,
} from '../api/client'
import { navigate, PageLink, PageNotFound, pageUrl, usePagePath } from '../navigation'
import { CaseEditor } from './CaseEditor'

export function TeacherCases() {
  const createdDraft = useRef<CaseDraft | null>(null)
  const path = usePagePath('teacher')
  const caseId = /^cases\/([^/]+)\/edit$/.exec(path)?.[1]
  const [cases, setCases] = useState<CaseSummary[]>([])
  const [draft, setDraft] = useState<CaseDraft | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  async function loadCases() {
    setLoading(true)
    setError('')
    try {
      setCases(await listTeacherCases())
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '病例列表加载失败。')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void loadCases()
  }, [])

  useEffect(() => {
    setDraft(null)
    if (!caseId) return
    if (createdDraft.current?.case_id === caseId) {
      setDraft(createdDraft.current)
      createdDraft.current = null
      return
    }
    let cancelled = false
    setLoading(true)
    setError('')
    getCaseDraft(caseId).then((value) => { if (!cancelled) setDraft(value) })
      .catch((error: unknown) => { if (!cancelled) setError(error instanceof ApiError ? error.message : '病例草稿加载失败。') })
      .finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [caseId])

  async function handleCreate() {
    setLoading(true)
    setError('')
    try {
      const nextDraft = await createTeacherCase()
      createdDraft.current = nextDraft
      navigate(pageUrl('teacher', `cases/${nextDraft.case_id}/edit`))
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '病例创建失败。')
    } finally {
      setLoading(false)
    }
  }

  if (draft) {
    return (
      <CaseEditor
        initialDraft={draft}
        onClose={() => {
          navigate(pageUrl('teacher', 'cases'))
          setDraft(null)
          void loadCases()
        }}
      />
    )
  }

  if (path && path !== 'cases' && !caseId) return <PageNotFound portal="teacher" />
  if (caseId) return <section className="teacher-workspace"><PageLink href={pageUrl('teacher', 'cases')}>← 返回病例库</PageLink><p>{error || '正在加载病例…'}</p></section>

  return (
    <section className="teacher-workspace" aria-labelledby="teacher-cases-title">
      <header className="workspace-header">
        <div>
          <h2 id="teacher-cases-title">病例库</h2>
        </div>
        <button className="button" type="button" disabled={loading} onClick={() => void handleCreate()}>
          新建病例
        </button>
      </header>

      {error && <p className="form-error">{error}</p>}
      {loading && <p className="empty-state">正在加载病例…</p>}
      {!loading && cases.length === 0 && <p className="empty-state">还没有病例。创建第一个文字教学病例吧。</p>}

      <div className="case-list">
        {cases.map((item) => (
          <article key={item.id}>
            <div>
              <span>{item.code}</span>
              <h3>{item.draft?.title_internal ?? '无草稿'}</h3>
            </div>
            <div className="case-list__meta">
              <span>{item.latest_published ? `已发布 v${item.latest_published.version_number}` : '尚未发布'}</span>
              <PageLink className="button button--secondary button--link" href={pageUrl('teacher', `cases/${item.id}/edit`)}>编辑病例</PageLink>
            </div>
          </article>
        ))}
      </div>
    </section>
  )
}
