import { navigate, pageUrl, usePagePath } from '../navigation'
import { type FormEvent, useEffect, useState } from 'react'

import {
  ApiError,
  TeacherAssignment,
  TeacherResponseRow,
  TeacherSessionRecord,
  getTeacherSessionRecord,
  listTeacherResponses,
  saveTeacherReview,
} from '../api/client'
import { ConsultationConversation } from '../ConsultationConversation'
import { PhysicalExamDialog } from '../PhysicalExamDialog'

const attemptNames = {
  not_started: '未开始',
  active: '练习中',
  completed: '已提交',
  expired: '已超时',
}

function elapsed(seconds: number | null) {
  if (seconds === null) return '—'
  const minutes = Math.floor(seconds / 60)
  return `${minutes} 分 ${seconds % 60} 秒`
}

function visitDate(startedAt: string) {
  const date = new Date(startedAt)
  if (Number.isNaN(date.getTime())) return startedAt.slice(0, 10)
  const parts = new Intl.DateTimeFormat('zh-CN', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(date)
  const value = (type: Intl.DateTimeFormatPartTypes) => parts.find((part) => part.type === type)?.value ?? ''
  return `${value('year')}-${value('month')}-${value('day')}`
}

function recordNumber(sessionId: string) {
  let hash = 0
  for (const character of sessionId) hash = (hash * 31 + character.charCodeAt(0)) >>> 0
  return String(10_000_000 + (hash % 90_000_000))
}

export function TeacherResponses({
  assignment,
  onClose,
}: {
  assignment: TeacherAssignment
  onClose: () => void
}) {
  const path = usePagePath('teacher')
  const sessionId = path.split('/')[3]
  useEffect(() => {
    setRecord(null)
    if (!sessionId) return
    let cancelled = false
    setLoading(true)
    setError('')
    getTeacherSessionRecord(sessionId).then((value) => {
      if (!cancelled) { setRecord(value); loadReviewDraft(value) }
    }).catch((error: unknown) => {
      if (!cancelled) setError(error instanceof ApiError ? error.message : '学员练习记录加载失败。')
    }).finally(() => { if (!cancelled) setLoading(false) })
    return () => { cancelled = true }
  }, [sessionId])

  const [rows, setRows] = useState<TeacherResponseRow[]>([])
  const [record, setRecord] = useState<TeacherSessionRecord | null>(null)
  const [loading, setLoading] = useState(true)
  const [savingReview, setSavingReview] = useState(false)
  const [error, setError] = useState('')
  const [reviewScores, setReviewScores] = useState<Record<string, string>>({})
  const [reviewReasons, setReviewReasons] = useState<Record<string, string>>({})
  const [teacherComment, setTeacherComment] = useState('')
  const [physicalExamOpen, setPhysicalExamOpen] = useState(false)

  useEffect(() => {
    listTeacherResponses(assignment.id)
      .then(setRows)
      .catch((requestError: unknown) => {
        setError(requestError instanceof ApiError ? requestError.message : '学员练习记录列表加载失败。')
      })
      .finally(() => setLoading(false))
  }, [assignment.id])

  function loadReviewDraft(nextRecord: TeacherSessionRecord) {
    const scores: Record<string, string> = {}
    const reasons: Record<string, string> = {}
    nextRecord.assessment?.scoring_items.forEach((item) => {
      scores[item.code] = item.effective_score === null ? '' : String(item.effective_score)
      reasons[item.code] = item.adjustment_reason
    })
    setReviewScores(scores)
    setReviewReasons(reasons)
    setTeacherComment(nextRecord.latest_review?.comment ?? '')
  }

  async function submitReview(event: FormEvent) {
    event.preventDefault()
    if (!record?.assessment) return
    const scores: Array<{ code: string; score: number | null; reason: string }> = []
    for (const item of record.assessment.scoring_items) {
      const rawValue = reviewScores[item.code]?.trim() ?? ''
      const parsedValue = rawValue === '' ? null : Number(rawValue)
      const hadOverride = Boolean(record.latest_review?.score_overrides[item.code])
      const baseScore = item.automatic_score
      const differsFromBase = parsedValue !== baseScore
      if (!hadOverride && !differsFromBase) continue
      const reason = reviewReasons[item.code]?.trim() ?? ''
      if (!reason) {
        setError(`调整“${item.label}”时必须填写理由。`)
        return
      }
      scores.push({ code: item.code, score: parsedValue, reason })
    }
    setSavingReview(true)
    setError('')
    try {
      await saveTeacherReview(record.id, { comment: teacherComment, scores })
      const [nextRecord, nextRows] = await Promise.all([
        getTeacherSessionRecord(record.id),
        listTeacherResponses(assignment.id),
      ])
      setRecord(nextRecord)
      setRows(nextRows)
      loadReviewDraft(nextRecord)
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '教师复核保存失败。')
    } finally {
      setSavingReview(false)
    }
  }

  if (record) {
    return (
      <section className="teacher-workspace response-record" aria-labelledby="student-record-title">
        <header className="workspace-header">
          <div>
            <button className="text-button" type="button" onClick={() => navigate(pageUrl('teacher', `assignments/${assignment.id}/responses`))}>← 返回学员练习记录</button>
            <h2 id="student-record-title">{record.student_name}的练习记录</h2>
            <p>{record.student_email} · {attemptNames[record.status]}</p>
          </div>
          {record.assessment && (
            <div className="record-score">
              <strong>{record.assessment.final_score}</strong>
              <span>/ {record.assessment.scored_maximum}</span>
              {record.assessment.final_score !== record.assessment.automatic_score && <small>自动得分 {record.assessment.automatic_score}</small>}
              {record.assessment.provisional && <small>含待评价项，总分 {record.assessment.maximum_score}</small>}
            </div>
          )}
        </header>
        {error && <p className="form-error">{error}</p>}

        <section className="record-section">
          <h3>完整问诊记录</h3>
          <ConsultationConversation
            session={record}
            studentLabel="学员"
            onOpenPhysicalExam={record.physical_exam_result ? () => setPhysicalExamOpen(true) : undefined}
          />
        </section>

        <section className="record-section">
          <h3>病例记录</h3>
          <div className="case-record-review">
            <article className="case-record-review__identity">
              <h4>基本信息</h4>
              <dl>
                <div><dt>患者化名</dt><dd>{record.patient_name}</dd></div>
                <div><dt>科室</dt><dd>口腔粘膜科</dd></div>
                <div><dt>就诊日期</dt><dd>{visitDate(record.started_at)}</dd></div>
                <div><dt>流水号</dt><dd>{recordNumber(record.id)}</dd></div>
              </dl>
            </article>
            {[
              ['主诉', record.case_record?.chief_complaint ?? record.case_draft?.chief_complaint ?? ''],
              ['现病史', record.case_record?.present_illness ?? record.case_draft?.present_illness ?? ''],
              ['既往史', record.case_record?.past_history ?? record.case_draft?.past_history ?? ''],
              ['家族史', record.case_record?.family_history ?? record.case_draft?.family_history ?? ''],
              ['专科检查', record.case_record?.specialty_exam ?? record.physical_exam_result?.findings_text ?? ''],
              ['诊断', record.case_record?.diagnosis ?? record.case_draft?.diagnosis ?? ''],
              ['处理', record.case_record?.treatment ?? record.case_draft?.treatment ?? ''],
              ['医嘱', record.case_record?.medical_advice ?? record.case_draft?.medical_advice ?? ''],
            ].map(([label, value]) => (
              <article key={label}>
                <h4>{label}</h4>
                <p className={value ? '' : 'is-empty'}>{value || '未填写'}</p>
              </article>
            ))}
          </div>
        </section>

        {record.assessment && record.status !== 'active' && (
          <section className="record-section teacher-review">
            <h3 id="teacher-comment-heading">教师评语</h3>
            {record.latest_review && <p>当前为第 {record.latest_review.revision} 版复核，由 {record.latest_review.reviewer_name} 于 {new Date(record.latest_review.created_at).toLocaleString()} 保存。</p>}
            {assignment.feedback_released_at ? (
              <p className="review-frozen">反馈已发布，复核成绩和评语已经冻结。</p>
            ) : (
              <form onSubmit={submitReview}>
                <div className="review-score-grid">
                  {record.assessment.scoring_items.map((item) => (
                    <article key={item.code}>
                      <div><strong>{item.label}</strong><small>{item.evaluation_method === 'teacher' ? '教师评价' : '规则评分'}：{item.automatic_score ?? '待评价'} / {item.max_score}</small></div>
                      <label>
                        复核分数
                        <input
                          type="number"
                          min="0"
                          max={item.max_score}
                          step="0.5"
                          value={reviewScores[item.code] ?? ''}
                          onChange={(event) => setReviewScores((current) => ({ ...current, [item.code]: event.target.value }))}
                        />
                      </label>
                      <label>
                        改分理由（改分时必填）
                        <input
                          value={reviewReasons[item.code] ?? ''}
                          onChange={(event) => setReviewReasons((current) => ({ ...current, [item.code]: event.target.value }))}
                          placeholder="说明复核依据"
                        />
                      </label>
                    </article>
                  ))}
                </div>
                <textarea aria-labelledby="teacher-comment-heading" rows={4} value={teacherComment} onChange={(event) => setTeacherComment(event.target.value)} placeholder="反馈发布后学员可见" />
                <button className="button" type="submit" disabled={savingReview}>{savingReview ? '保存中…' : '保存复核版本'}</button>
              </form>
            )}
          </section>
        )}

        <PhysicalExamDialog
          result={record.physical_exam_result}
          open={physicalExamOpen}
          onClose={() => setPhysicalExamOpen(false)}
        />
      </section>
    )
  }

  return (
    <section className="teacher-workspace" aria-labelledby="assignment-responses-title">
      <header className="workspace-header">
        <div>
          <button className="text-button" type="button" onClick={onClose}>← 返回问诊任务</button>
          <h2 id="assignment-responses-title">{assignment.title} · 学员练习记录</h2>
        </div>
      </header>
      {error && <p className="form-error">{error}</p>}
      {loading && rows.length === 0 && <p className="empty-state">正在加载学员练习记录…</p>}
      <div className="response-table-wrap">
        <table className="response-table">
          <thead><tr><th scope="col">学员姓名</th><th scope="col">学员邮箱</th><th>状态</th><th>用时</th><th>当前得分</th><th /></tr></thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.student_id}>
                <td><strong>{row.display_name}</strong></td>
                <td><small>{row.email}</small></td>
                <td>{attemptNames[row.attempt_status]}</td>
                <td>{elapsed(row.elapsed_seconds)}</td>
                <td>{row.score ? `${row.score.final_score} / ${row.score.scored_maximum}` : '—'}</td>
                <td><button className="text-button" type="button" disabled={!row.session_id || loading} onClick={() => row.session_id && navigate(pageUrl('teacher', `assignments/${assignment.id}/responses/${row.session_id}`))}>查看练习记录</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
