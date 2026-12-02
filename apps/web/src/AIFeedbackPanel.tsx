import { useEffect, useState } from 'react'

import { AIFeedbackEvidence, aiFeedbackCategories } from './AIFeedbackEvidence'
import {
  type AIFeedbackState,
  ApiError,
  getStudentAIFeedback,
  getTeacherAIFeedback,
  retryStudentAIFeedback,
} from './api/client'

const failureMessages: Record<string, string> = {
  textbook_unavailable: '教材资料暂不可用。',
  configuration_error: 'AI 评语服务暂不可用。',
  input_too_long: '本次练习记录过长，暂无法生成评语。',
  invalid_feedback: 'AI 返回的评语或引用有误，可以重新生成。',
}

function isPending(state: AIFeedbackState | null | undefined) {
  return state?.status === 'queued' || state?.status === 'running'
}

export function AIFeedbackPanel({ sessionId, initial, teacher = false }: {
  sessionId: string
  initial?: AIFeedbackState
  teacher?: boolean
}) {
  const [state, setState] = useState<AIFeedbackState | null | undefined>(initial)
  const [attempt, setAttempt] = useState(0)
  const [loadError, setLoadError] = useState('')
  const [queueError, setQueueError] = useState('')
  const [requesting, setRequesting] = useState(false)
  const shouldPoll = state === undefined || isPending(state)
  const Heading = teacher ? 'h3' : 'h4'

  useEffect(() => {
    if (!shouldPoll) return
    const load = teacher ? getTeacherAIFeedback : getStudentAIFeedback
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    async function refresh() {
      try {
        const next = await load(sessionId)
        if (cancelled) return
        setState(next)
        setLoadError('')
        if (isPending(next)) timer = setTimeout(refresh, 2500)
      } catch (cause) {
        if (!cancelled) {
          setLoadError(cause instanceof ApiError ? cause.message : '暂时无法读取 AI 评语。')
        }
      }
    }
    void refresh()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [attempt, sessionId, shouldPoll, teacher])

  async function requestFeedback() {
    setRequesting(true)
    setQueueError('')
    try {
      setState(await retryStudentAIFeedback(sessionId))
    } catch (cause) {
      setQueueError(cause instanceof ApiError ? cause.message : '暂时无法提交 AI 评语请求。')
    } finally {
      setRequesting(false)
    }
  }

  if (state === null) return null

  return (
    <section className={teacher ? 'record-section ai-feedback' : 'feedback-card ai-feedback'} aria-labelledby="ai-feedback-heading">
      <Heading id="ai-feedback-heading">AI 带教评语</Heading>
      <div className="ai-feedback" aria-live="polite">
        {loadError ? (
          <p className="form-error">{loadError}</p>
        ) : !state ? (
          <p>正在读取 AI 评语状态…</p>
        ) : isPending(state) ? (
          <p>AI 正在生成评语。完成后会在这里显示。</p>
        ) : state.status === 'disabled' ? (
          <p>AI 评语服务暂未开启。</p>
        ) : state.status === 'failed' ? (
          <p>{failureMessages[state.error_code] ?? (teacher ? 'AI 评语生成失败，学员可在练习页面重试。' : 'AI 评语生成失败，可以重新生成。')}</p>
        ) : (
          state.items.map((item, index) => (
            <article className="ai-feedback-item" key={index}>
              <h5>{aiFeedbackCategories[item.category]}</h5>
              {item.needs_review && <p className="ai-feedback-review-note">证据待补充</p>}
              <p>{item.comment}</p>
              <AIFeedbackEvidence item={item} />
            </article>
          ))
        )}
      </div>
      {loadError && (
        <div><button className="button button--secondary" type="button" onClick={() => {
          setLoadError('')
          setAttempt((current) => current + 1)
        }}>刷新 AI 评语</button></div>
      )}
      {!teacher && state?.status === 'failed' && (
        <div><button className="button button--secondary" type="button" onClick={requestFeedback} disabled={requesting}>
          {requesting ? '正在提交…' : '重新生成评语'}
        </button></div>
      )}
      {queueError && <p className="form-error" role="alert">{queueError}</p>}
    </section>
  )
}
