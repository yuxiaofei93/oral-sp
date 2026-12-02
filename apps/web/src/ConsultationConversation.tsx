import { Fragment, type ReactNode, type Ref } from 'react'

import type { SimulationSession } from './api/client'
import { hasPatientPortrait, PatientPortrait } from './PatientPortrait'

const MESSAGE_TIME_GAP_MS = 5 * 60 * 1000
const conversationClock = new Intl.DateTimeFormat('zh-CN', {
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})
const messageDateTime = new Intl.DateTimeFormat('zh-CN', {
  dateStyle: 'medium',
  timeStyle: 'medium',
  hourCycle: 'h23',
})

export function MessageTime({ timestamp }: { timestamp: string }) {
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return <span>时间未记录</span>
  const fullTime = messageDateTime.format(date)
  return <time dateTime={timestamp}>{fullTime}</time>
}

export function ConversationTime({ timestamp, previous }: { timestamp: string; previous?: string }) {
  const date = new Date(timestamp)
  if (Number.isNaN(date.getTime())) return null
  const gap = date.getTime() - Date.parse(previous ?? '')
  if (Number.isFinite(gap) && gap < MESSAGE_TIME_GAP_MS) return null
  return <div className="conversation__time">{conversationClock.format(date)}</div>
}

export function MessageAvatar({ role, patientName, portraitId, studentLabel = '我' }: {
  role: 'patient' | 'student' | 'system'
  patientName: string
  portraitId?: string
  studentLabel?: string
}) {
  const label = role === 'patient' ? patientName : role === 'student' ? studentLabel : '体格检查'
  return (
    <span className="message__avatar" role="img" aria-label={label} title={label}>
      {role === 'patient' && portraitId ? <PatientPortrait id={portraitId} /> : (
        role === 'system' ? '检' : role === 'student' ? Array.from(studentLabel)[0] : Array.from(patientName)[0]
      )}
    </span>
  )
}

export function ConsultationConversation({
  session, onOpenPhysicalExam, scrollRef, live = false, studentLabel, children,
}: {
  session: Pick<SimulationSession, 'patient_name' | 'patient_avatar_asset_id' | 'started_at' | 'opening_statement' | 'messages'>
  onOpenPhysicalExam?: () => void
  scrollRef?: Ref<HTMLDivElement>
  live?: boolean
  studentLabel?: string
  children?: ReactNode
}) {
  const patientName = session.patient_name || '标准化患者'
  const portraitId = hasPatientPortrait(session.patient_avatar_asset_id) ? session.patient_avatar_asset_id : undefined
  return (
    <div className="conversation consultation-conversation" role={live ? 'log' : 'region'} aria-label="问诊记录" ref={scrollRef}>
      <ConversationTime timestamp={session.started_at} />
      <article className="message message--patient" id="consultation-turn-0" tabIndex={0}>
        <MessageAvatar role="patient" patientName={patientName} portraitId={portraitId} />
        <p>{session.opening_statement}</p>
        <footer className="message__meta">
          <MessageTime timestamp={session.started_at} />
        </footer>
      </article>
      {session.messages.map((message, index) => (
        <Fragment key={message.id}>
          <ConversationTime timestamp={message.created_at} previous={session.messages[index - 1]?.created_at ?? session.started_at} />
          <article className={`message message--${message.role}`} id={`consultation-turn-${message.sequence}`} tabIndex={0}>
            <MessageAvatar role={message.role} studentLabel={studentLabel} patientName={patientName} portraitId={portraitId} />
            <p>{message.content}</p>
            {message.kind === 'physical_exam_result' && onOpenPhysicalExam && (
              <button className="physical-exam-message-link" type="button" onClick={onOpenPhysicalExam}>
                查看完整体格检查资料
              </button>
            )}
            <footer className="message__meta">
              <MessageTime timestamp={message.created_at} />
            </footer>
            {message.response_status === 'failed' && <small>{live ? '回答生成失败，可安全重试' : '回答生成失败'}</small>}
          </article>
        </Fragment>
      ))}
      {children}
    </div>
  )
}
