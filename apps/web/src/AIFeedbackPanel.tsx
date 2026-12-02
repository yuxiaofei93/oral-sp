import { useEffect, useState } from 'react'

import { AIFeedbackEvidence, aiFeedbackCategories } from './AIFeedbackEvidence'
import { type AIFeedbackState, ApiError, getTeacherAIFeedback } from './api/client'

const failureMessages: Record<string, string> = {
  textbook_unavailable: '教材资料暂不可用。',
  configuration_error: 'AI 评语服务暂不可用。',
  input_too_long: '本次练习记录过长，暂无法生成评语。',
  invalid_feedback: '模型返回的评语或引用未通过校验。',
}

export function useAIFeedback(
  sessionId: string | undefined,
  load: (id: string) => Promise<AIFeedbackState | null>,
  initial?: AIFeedbackState,
) {
  const [state, setState] = useState<AIFeedbackState | null | undefined>(initial)
  const [loadError, setLoadError] = useState<'retrying' | 'unavailable'>()

  useEffect(() => {
    if (!sessionId || (initial && initial.status !== 'queued' && initial.status !== 'running')) return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>

    async function refresh(id: string) {
      try {
        const next = await load(id)
        if (cancelled) return
        setState(next)
        setLoadError(undefined)
        if (next?.status === 'queued' || next?.status === 'running') {
          timer = setTimeout(() => void refresh(id), 2500)
        }
      } catch (cause) {
        if (cancelled) return
        const retry = !(cause instanceof ApiError) || cause.status >= 500 || cause.status === 429
        setLoadError(retry ? 'retrying' : 'unavailable')
        if (retry) timer = setTimeout(() => void refresh(id), 5000)
      }
    }

    void refresh(sessionId)
    return () => { cancelled = true; clearTimeout(timer) }
  }, [initial, load, sessionId])

  return { state, loadError }
}

export function AIFeedbackItems({ items }: { items: AIFeedbackState['items'] }) {
  return items.map((item, index) => (
    <article className="ai-feedback-item" key={index}>
      <h5>{aiFeedbackCategories[item.category]}</h5>
      {item.needs_review && <p className="ai-feedback-review-note">证据待补充</p>}
      <p>{item.comment}</p>
      <AIFeedbackEvidence item={item} />
    </article>
  ))
}

export function TeacherAIFeedbackPanel({ sessionId, initial }: {
  sessionId: string
  initial: AIFeedbackState
}) {
  const { state, loadError } = useAIFeedback(sessionId, getTeacherAIFeedback, initial)
  if (state === null) return null

  return (
    <section className="record-section ai-feedback" aria-labelledby="ai-feedback-heading">
      <h3 id="ai-feedback-heading">AI 带教评语</h3>
      {state?.status === 'ready' ? <AIFeedbackItems items={state.items} /> : (
        <p role="status">
          {loadError ? '暂时无法读取 AI 评语状态。'
            : state?.status === 'failed' ? failureMessages[state.error_code] ?? 'AI 评语生成失败。'
              : state?.status === 'disabled' ? 'AI 评语服务暂未开启。'
                : 'AI 评语生成中。'}
        </p>
      )}
    </section>
  )
}
