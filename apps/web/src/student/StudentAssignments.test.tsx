import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { StudentAssignments } from './StudentAssignments'

const emptyCaseDraft = {
  chief_complaint: '',
  present_illness: '',
  past_history: '',
  family_history: '',
  diagnosis: '',
  treatment: '',
  medical_advice: '',
}

const session = {
  id: 'session-1',
  assignment_id: 'assignment-1',
  assignment_title: '牙周问诊练习',
  patient_name: '陈女士',
  opening_statement: '医生您好，我的牙龈总是疼。',
  status: 'active',
  stage: 'interview',
  interview_status: 'interviewing',
  started_at: '2026-08-04T01:00:00Z',
  deadline_at: '2099-08-04T01:20:00Z',
  interview_ended_at: null,
  completed_at: null,
  remaining_seconds: 1200,
  messages: [],
  case_draft: emptyCaseDraft,
  case_draft_revision: 0,
  case_record: null,
  physical_exam_result: null,
}

describe('StudentAssignments', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  it('starts an assigned exam and sends a retryable question over LAN HTTP', async () => {
    vi.stubGlobal('crypto', { getRandomValues: globalThis.crypto.getRandomValues.bind(globalThis.crypto) })
    const sessionWithPortrait = { ...session, patient_avatar_asset_id: 'portrait-middle-aged-female-1' }
    const questionRequests: Array<{ content: string; client_message_id: string }> = []
    let resolvePatientQuestion: ((response: Response) => void) | undefined
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = String(input)
      if (url.endsWith('/student/assignments/')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'assignment-1',
                title: '牙周问诊练习',
                difficulty: 'intermediate',
                duration_minutes: 20,
                opens_at: '2026-08-04T00:00:00Z',
                deadline_at: '2099-08-04T02:00:00Z',
                status: 'open',
                feedback_released_at: null,
                attempt_status: 'not_started',
                session_id: null,
              },
            ]),
            { status: 200 },
          ),
        )
      }
      if (url.endsWith('/csrf/')) {
        return Promise.resolve(new Response('{"csrf_token":"student-csrf"}', { status: 200 }))
      }
      if (url.endsWith('/assignment-1/session/')) {
        return Promise.resolve(new Response(JSON.stringify({ created: true, session: sessionWithPortrait }), { status: 201 }))
      }
      if (url.endsWith('/session-1/messages/')) {
        const body = JSON.parse(String(init?.body))
        expect(body.client_message_id).toMatch(/^question_[a-f0-9]{32}$/)
        questionRequests.push(body)
        return new Promise<Response>((resolve) => {
          resolvePatientQuestion = resolve
        })
      }
      if (url.endsWith('/student/sessions/session-1/')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              ...sessionWithPortrait,
              messages: [
                { id: 'm1', sequence: 1, role: 'student', content: '有多久了？', response_status: 'completed', created_at: '2026-08-04T01:00:04Z' },
                { id: 'm2', sequence: 2, role: 'patient', content: '差不多三年。', response_status: 'not_applicable', created_at: '2026-08-04T01:00:05Z' },
              ],
            }),
            { status: 200 },
          ),
        )
      }
      return Promise.reject(new Error(`unexpected request: ${url}`))
    })

    render(<StudentAssignments />)
    expect(await screen.findByRole('heading', { name: '问诊任务' })).toBeInTheDocument()
    expect(screen.queryByText('STUDENT EXAMS')).not.toBeInTheDocument()
    expect(screen.queryByText('每个任务仅有一次练习机会。开始后由服务端记录倒计时。')).not.toBeInTheDocument()
    expect(screen.getByText('20 分钟')).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: '开放时间' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: '最晚截止时间' })).toBeInTheDocument()
    const taskRow = screen.getByRole('row', { name: /牙周问诊练习/ })
    expect(within(taskRow).getByText(/2026年/)).toHaveAttribute('datetime', '2026-08-04T00:00:00Z')
    expect(within(taskRow).getByText(/2099年/)).toHaveAttribute('datetime', '2099-08-04T02:00:00Z')
    expect(screen.queryByText(/中级/)).not.toBeInTheDocument()
    await waitFor(() => screen.getByRole('button', { name: '开始练习' }))
    fireEvent.click(screen.getByRole('button', { name: '开始练习' }))
    await waitFor(() => screen.getByRole('heading', { name: '牙周问诊练习' }))
    const consultation = screen.getByRole('region', { name: '与陈女士问诊' })
    expect(consultation.querySelectorAll('.patient-portrait')).toHaveLength(2)
    expect(screen.queryByRole('navigation', { name: '问诊阶段' })).not.toBeInTheDocument()
    expect(screen.queryByText('标准化患者在线')).not.toBeInTheDocument()
    expect(screen.queryByText(/条记录/)).not.toBeInTheDocument()
    const questionInput = screen.getByPlaceholderText('输入你想向患者了解的问题…')
    expect(questionInput).toBeInTheDocument()
    await waitFor(() => expect(questionInput).toHaveFocus())
    expect(screen.getByText('病例编辑')).toBeInTheDocument()
    const basicInformation = screen.getByRole('region', { name: '基本信息' })
    expect(basicInformation).toHaveTextContent('患者化名陈女士')
    expect(basicInformation).toHaveTextContent('科室口腔粘膜科')
    expect(basicInformation).toHaveTextContent('就诊日期2026-08-04')
    expect(within(basicInformation).getByText(/^\d{8}$/)).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: '诊断' })).not.toHaveAttribute('readonly')

    const conversation = screen.getByRole('log', { name: '问诊记录' })
    expect(within(conversation).getByRole('img', { name: '陈女士' }).querySelector('.patient-portrait')).toBeInTheDocument()
    expect(within(conversation).getByRole('time')).toHaveAttribute('datetime', session.started_at)
    expect(screen.getByRole('button', { name: '发送问题' })).toBeDisabled()
    Object.defineProperty(conversation, 'scrollHeight', { configurable: true, value: 500 })
    fireEvent.change(screen.getByLabelText('向患者提问'), { target: { value: '有多久了？' } })
    fireEvent.click(screen.getByRole('button', { name: '发送问题' }))
    expect(questionInput).toHaveValue('')
    questionInput.blur()

    const outgoingMessage = await screen.findByText('有多久了？')
    expect(within(conversation).getByRole('img', { name: '我' })).toBeInTheDocument()
    expect(within(conversation).getAllByRole('time')).toHaveLength(2)
    const thinking = screen.getByRole('status')
    expect(thinking).toHaveTextContent('患者正在思考')
    expect(outgoingMessage.compareDocumentPosition(thinking) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByRole('button', { name: '结束问诊并提交' })).toBeDisabled()
    expect(conversation.scrollTop).toBe(500)

    await waitFor(() => expect(questionRequests).toHaveLength(1))
    act(() => {
      resolvePatientQuestion?.(new Response(JSON.stringify({ detail: '患者暂时无法回答。' }), { status: 503 }))
    })
    expect(await screen.findByText('发送未确认，可重试')).toBeInTheDocument()
    expect(questionInput).toHaveValue('有多久了？')
    fireEvent.click(screen.getByRole('button', { name: '发送问题' }))
    expect(questionInput).toHaveValue('')
    await waitFor(() => expect(questionRequests).toHaveLength(2))
    expect(questionRequests[1]).toEqual(questionRequests[0])

    act(() => {
      resolvePatientQuestion?.(
        new Response(
          JSON.stringify({
            reused: false,
            interaction_type: 'patient_answer',
            student_message: { id: 'm1' },
            patient_message: { id: 'm2' },
          }),
          { status: 200 },
        ),
      )
    })
    await waitFor(() => expect(screen.getByText('差不多三年。')).toBeInTheDocument())
    expect(questionInput).toHaveValue('')
    expect(within(conversation).getAllByText('有多久了？')).toHaveLength(1)
    expect(within(conversation).getAllByRole('time').map((time) => time.getAttribute('datetime'))).toEqual([
      session.started_at,
      '2026-08-04T01:00:04Z',
      '2026-08-04T01:00:05Z',
    ])
    expect(within(conversation).queryByText(/· #\d+/)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: '结束问诊并提交' })).toBeEnabled()
    await waitFor(() => expect(questionInput).toHaveFocus())
    expect(fetchMock).toHaveBeenCalled()
  })

  it('shows unavailable and finished task states without offering a new attempt', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/student/assignments/')) {
        return Promise.resolve(new Response(JSON.stringify([
          {
            id: 'assignment-not-open',
            title: '尚未开放任务',
            duration_minutes: 30,
            opens_at: '2099-08-04T00:00:00Z',
            deadline_at: '2099-08-04T02:00:00Z',
            status: 'open',
            feedback_released_at: null,
            attempt_status: 'not_started',
            session_id: null,
          },
          {
            id: 'assignment-closed',
            title: '已经截止任务',
            duration_minutes: 40,
            opens_at: '2026-08-04T00:00:00Z',
            deadline_at: '2099-08-04T02:00:00Z',
            status: 'closed',
            feedback_released_at: null,
            attempt_status: 'not_started',
            session_id: null,
          },
          {
            id: 'assignment-expired',
            title: '已经超时任务',
            duration_minutes: 60,
            opens_at: '2026-08-04T00:00:00Z',
            deadline_at: '2099-08-04T02:00:00Z',
            status: 'open',
            feedback_released_at: null,
            attempt_status: 'expired',
            session_id: 'session-expired',
          },
        ]), { status: 200 }))
      }
      return Promise.reject(new Error(`unexpected request: ${url}`))
    })

    render(<StudentAssignments />)

    expect(await screen.findByRole('button', { name: '尚未开放' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '已截止' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '查看记录' })).toBeEnabled()
    expect(screen.getByText('已超时')).toBeInTheDocument()
  })

  it('reviews blank fields and ends the interview with one submission confirmation', async () => {
    const completedDraft = {
      chief_complaint: '牙龈疼痛约三年。',
      present_illness: '三年前开始反复牙龈疼痛。',
      past_history: '否认重大疾病史。',
      family_history: '无相关家族史。',
      diagnosis: '慢性牙周炎。',
      treatment: '完善牙周探诊。',
      medical_advice: '保持口腔卫生，按期复诊。',
    }
    let revision = 0
    let savedDraft = emptyCaseDraft
    let aiRequests = 0
    const patchRequests: Array<{ expected_revision: number; case_draft: typeof emptyCaseDraft }> = []
    const completionRequests: Array<{ expected_revision: number; case_record: typeof emptyCaseDraft }> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = String(input)
      if (url.endsWith('/student/assignments/')) {
        return Promise.resolve(new Response(JSON.stringify([{
          id: 'assignment-1',
          title: '牙周问诊练习',
          difficulty: 'intermediate',
          duration_minutes: 20,
          opens_at: '2026-08-04T00:00:00Z',
          deadline_at: '2099-08-04T02:00:00Z',
          status: 'open',
          feedback_released_at: null,
          attempt_status: 'active',
          session_id: 'session-1',
        }]), { status: 200 }))
      }
      if (url.endsWith('/csrf/')) {
        return Promise.resolve(new Response('{"csrf_token":"student-csrf"}', { status: 200 }))
      }
      if (url.endsWith('/student/sessions/session-1/')) {
        return Promise.resolve(new Response(JSON.stringify({
          ...session,
          messages: [],
        }), { status: 200 }))
      }
      if (url.endsWith('/session-1/draft/')) {
        const body = JSON.parse(String(init?.body))
        expect(body.expected_revision).toBe(revision)
        patchRequests.push(body)
        savedDraft = body.case_draft
        revision += 1
        return Promise.resolve(new Response(JSON.stringify({
          case_draft: savedDraft,
          case_draft_revision: revision,
        }), { status: 200 }))
      }
      if (url.endsWith('/session-1/ai-feedback/')) {
        expect(init?.method).toBeUndefined()
        aiRequests += 1
        if (aiRequests === 1) {
          return Promise.resolve(Response.json({ status: 'queued', items: [], error_code: '' }))
        }
        if (aiRequests === 2) {
          return Promise.resolve(Response.json({ status: 'running', items: [], error_code: '' }))
        }
        return Promise.resolve(Response.json({
          status: 'ready',
          items: [{
            category: 'interview',
            comment: '建议补充发作时间的追问。',
            needs_review: false,
            evidence: [{ label: '病历 · 现病史', excerpt: completedDraft.present_illness }],
            sources: [],
          }],
          error_code: '',
        }))
      }
      if (url.endsWith('/session-1/complete/')) {
        const body = JSON.parse(String(init?.body))
        completionRequests.push(body)
        expect(body).toEqual({ expected_revision: revision, case_record: completedDraft, confirm_interview_end: true })
        revision += 1
        return Promise.resolve(new Response(JSON.stringify({
          reused: false,
          session: {
          ...session,
            status: 'completed',
            interview_status: 'ended',
            interview_ended_at: '2026-08-06T01:00:00Z',
            stage: 'completed',
            completed_at: '2026-08-06T01:00:00Z',
            remaining_seconds: 0,
            case_draft: completedDraft,
            case_draft_revision: revision,
            case_record: {
              ...completedDraft,
              specialty_exam: '',
              submitted_at: '2026-08-06T01:00:00Z',
            },
          },
        }), { status: 201 }))
      }
      return Promise.reject(new Error(`unexpected request: ${url}`))
    })

    render(<StudentAssignments />)
    await waitFor(() => screen.getByRole('button', { name: '继续练习' }))
    fireEvent.click(screen.getByRole('button', { name: '继续练习' }))
    await waitFor(() => screen.getByRole('heading', { name: '牙周问诊练习' }))

    const endButton = screen.getByRole('button', { name: '结束问诊并提交' })
    fireEvent.click(endButton)
    const confirmDialog = screen.getByRole('dialog', { name: '确认结束问诊并提交练习？' })
    expect(confirmDialog).toHaveTextContent('主诉、现病史、既往史、家族史、诊断、处理、医嘱')
    fireEvent.click(within(confirmDialog).getByRole('button', { name: '返回补充' }))
    expect(confirmDialog).not.toBeInTheDocument()
    expect(screen.getByLabelText('向患者提问')).toBeEnabled()
    expect(completionRequests).toEqual([])

    fireEvent.change(screen.getByRole('textbox', { name: '主诉' }), {
      target: { value: completedDraft.chief_complaint },
    })
    fireEvent.change(screen.getByRole('textbox', { name: '现病史' }), {
      target: { value: completedDraft.present_illness },
    })
    fireEvent.change(screen.getByRole('textbox', { name: '既往史' }), {
      target: { value: completedDraft.past_history },
    })
    fireEvent.change(screen.getByRole('textbox', { name: '家族史' }), {
      target: { value: completedDraft.family_history },
    })
    fireEvent.change(screen.getByRole('textbox', { name: '诊断' }), {
      target: { value: completedDraft.diagnosis },
    })
    fireEvent.change(screen.getByRole('textbox', { name: '处理' }), {
      target: { value: completedDraft.treatment },
    })
    fireEvent.change(screen.getByRole('textbox', { name: '医嘱' }), {
      target: { value: completedDraft.medical_advice },
    })

    await waitFor(() => expect(patchRequests).toHaveLength(1))
    expect(patchRequests[0]).toEqual({ expected_revision: 0, case_draft: completedDraft })
    expect(screen.getByText('已保存')).toBeInTheDocument()
    fireEvent.click(endButton)
    expect(screen.getByRole('dialog')).not.toHaveTextContent('尚未填写')
    fireEvent.click(screen.getByRole('button', { name: '确认提交' }))

    expect(await screen.findByText('已提交')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: '已提交' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '检查反馈是否发布' })).not.toBeInTheDocument()
    expect(completionRequests).toHaveLength(1)
    expect(screen.getByRole('textbox', { name: '主诉' })).toHaveAttribute('readonly')
    expect(screen.getByRole('textbox', { name: '诊断' })).toHaveAttribute('readonly')
    expect(screen.queryByLabelText('向患者提问')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '结束问诊并提交' })).not.toBeInTheDocument()
    expect(await screen.findByText('练习已提交，正在等待生成 AI 带教评语…')).toBeInTheDocument()
    expect(screen.getByRole('progressbar', { name: 'AI 带教评语生成进度' })).not.toHaveAttribute('value')
    expect(await screen.findByText('AI 正在生成带教评语…', {}, { timeout: 3500 })).toBeInTheDocument()
    expect(await screen.findByText('建议补充发作时间的追问。', {}, { timeout: 3500 })).toBeInTheDocument()
    const feedbackHeading = screen.getByRole('heading', { name: 'AI 带教评语' })
    expect(screen.getByRole('textbox', { name: '医嘱' }).compareDocumentPosition(feedbackHeading))
      .toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(feedbackHeading).toHaveFocus()
    expect(screen.getByRole('link', { name: '查看带教评语' })).toHaveAttribute('href', '#ai-feedback-heading')
    expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
  }, 8000)

  it('serializes in-flight draft changes and allows a failed save to retry', async () => {
    let resolveFirstSave: ((response: Response) => void) | undefined
    const draftRequests: Array<{ expected_revision: number; case_draft: typeof emptyCaseDraft }> = []
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = String(input)
      if (url.endsWith('/student/assignments/')) {
        return Promise.resolve(new Response(JSON.stringify([{
          id: 'assignment-1', title: '牙周问诊练习', difficulty: 'intermediate',
          duration_minutes: 20, opens_at: '2026-08-04T00:00:00Z',
          deadline_at: '2099-08-04T02:00:00Z', status: 'open', feedback_released_at: null,
          attempt_status: 'active', session_id: 'session-1',
        }]), { status: 200 }))
      }
      if (url.endsWith('/csrf/')) {
        return Promise.resolve(new Response('{"csrf_token":"student-csrf"}', { status: 200 }))
      }
      if (url.endsWith('/student/sessions/session-1/')) {
        return Promise.resolve(new Response(JSON.stringify(session), { status: 200 }))
      }
      if (url.endsWith('/session-1/draft/')) {
        const body = JSON.parse(String(init?.body))
        draftRequests.push(body)
        if (draftRequests.length === 1) {
          return new Promise<Response>((resolve) => { resolveFirstSave = resolve })
        }
        if (draftRequests.length === 2) {
          return Promise.resolve(new Response(JSON.stringify({ detail: '自动保存暂时失败。' }), { status: 503 }))
        }
        return Promise.resolve(new Response(JSON.stringify({
          case_draft: body.case_draft,
          case_draft_revision: 2,
        }), { status: 200 }))
      }
      return Promise.reject(new Error(`unexpected request: ${url}`))
    })

    render(<StudentAssignments />)
    fireEvent.click(await screen.findByRole('button', { name: '继续练习' }))
    await waitFor(() => screen.getByRole('heading', { name: '牙周问诊练习' }))
    fireEvent.change(screen.getByRole('textbox', { name: '主诉' }), {
      target: { value: '牙龈疼痛约三年。' },
    })
    await waitFor(() => expect(draftRequests).toHaveLength(1))
    expect(draftRequests[0].expected_revision).toBe(0)

    fireEvent.change(screen.getByRole('textbox', { name: '诊断' }), {
      target: { value: '慢性牙周炎。' },
    })
    act(() => {
      resolveFirstSave?.(new Response(JSON.stringify({
        case_draft: draftRequests[0].case_draft,
        case_draft_revision: 1,
      }), { status: 200 }))
    })

    await waitFor(() => expect(draftRequests).toHaveLength(2))
    expect(draftRequests[1].expected_revision).toBe(1)
    expect(draftRequests[1].case_draft.diagnosis).toBe('慢性牙周炎。')
    expect(await screen.findByRole('alert')).toHaveTextContent('自动保存暂时失败。')
    fireEvent.click(screen.getByRole('button', { name: '重试' }))

    await waitFor(() => expect(draftRequests).toHaveLength(3))
    expect(draftRequests[2]).toEqual(draftRequests[1])
    await waitFor(() => expect(screen.getByText('已保存')).toBeInTheDocument())
  })

  it('opens released physical exam results and keeps a reusable transcript link', async () => {
    const physicalExamResult = {
      release_id: 'release-1',
      released_at: '2026-08-04T01:03:00Z',
      access_reason: 'triggered',
      findings_text: '右下后牙区牙龈红肿，局部可见瘘管。',
      images: [{
        id: 1,
        kind: 'image',
        display_order: 0,
        filename: '口内照.jpg',
        content_type: 'image/jpeg',
        size_bytes: 2048,
        deidentified_confirmed: true,
        content_url: '/oral-sp/api/student/sessions/session-1/physical-exam/assets/1/content/',
      }],
      attachments: [{
        id: 2,
        kind: 'attachment',
        display_order: 0,
        filename: '检查记录.custom',
        content_type: 'application/x-custom',
        size_bytes: 1024,
        deidentified_confirmed: true,
        content_url: '/oral-sp/api/student/sessions/session-1/physical-exam/assets/2/content/',
      }],
    }
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/student/assignments/')) {
        return Promise.resolve(new Response(JSON.stringify([{
          id: 'assignment-1',
          title: '牙周问诊练习',
          difficulty: 'intermediate',
          duration_minutes: 20,
          opens_at: '2026-08-04T00:00:00Z',
          deadline_at: '2099-08-04T02:00:00Z',
          status: 'open',
          feedback_released_at: null,
          attempt_status: 'not_started',
          session_id: null,
        }]), { status: 200 }))
      }
      if (url.endsWith('/csrf/')) {
        return Promise.resolve(new Response('{"csrf_token":"student-csrf"}', { status: 200 }))
      }
      if (url.endsWith('/assignment-1/session/')) {
        return Promise.resolve(new Response(JSON.stringify({ created: true, session }), { status: 201 }))
      }
      if (url.endsWith('/session-1/messages/')) {
        return Promise.resolve(new Response(JSON.stringify({
          reused: false,
          interaction_type: 'physical_exam_released',
          student_message: { id: 'm1' },
          patient_message: { id: 'm2' },
        }), { status: 200 }))
      }
      if (url.endsWith('/student/sessions/session-1/')) {
        return Promise.resolve(new Response(JSON.stringify({
          ...session,
          physical_exam_result: physicalExamResult,
          messages: [
            { id: 'm1', sequence: 1, role: 'student', kind: 'chat', content: '可以检查一下您的口腔吗？', response_status: 'completed' },
            { id: 'm2', sequence: 2, role: 'patient', kind: 'physical_exam_consent', content: '可以，麻烦您检查吧。', response_status: 'not_applicable' },
            { id: 'm3', sequence: 3, role: 'system', kind: 'physical_exam_result', content: physicalExamResult.findings_text, response_status: 'not_applicable' },
            { id: 'm4', sequence: 4, role: 'patient', kind: 'patient_follow_up_question', content: '医生，我这个是什么病啊？', response_status: 'not_applicable' },
          ],
        }), { status: 200 }))
      }
      return Promise.reject(new Error(`unexpected request: ${url}`))
    })

    render(<StudentAssignments />)
    fireEvent.click(await screen.findByRole('button', { name: '开始练习' }))
    await waitFor(() => screen.getByLabelText('向患者提问'))
    fireEvent.change(screen.getByLabelText('向患者提问'), {
      target: { value: '可以检查一下您的口腔吗？' },
    })
    fireEvent.click(screen.getByRole('button', { name: '发送问题' }))

    const dialog = await screen.findByRole('dialog', { name: '口腔体格检查所见' })
    expect(dialog).toHaveTextContent('右下后牙区牙龈红肿，局部可见瘘管。')
    expect(within(screen.getByRole('region', { name: /专科检查/ })).getByText(
      '右下后牙区牙龈红肿，局部可见瘘管。',
    )).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /检查记录.custom/ })).toHaveAttribute(
      'href',
      physicalExamResult.attachments[0].content_url,
    )
    fireEvent.click(screen.getByRole('button', { name: '关闭体格检查结果' }))
    expect(screen.queryByRole('dialog', { name: '口腔体格检查所见' })).not.toBeInTheDocument()
    expect(screen.getByText('医生，我这个是什么病啊？')).toBeInTheDocument()
    expect(screen.getByPlaceholderText('回复患者，或继续向患者提问…')).toBeInTheDocument()
    expect(screen.getByLabelText('回复患者或继续问诊')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '查看完整体格检查资料' }))
    expect(screen.getByRole('dialog', { name: '口腔体格检查所见' })).toBeInTheDocument()
  })

  it.each([
    { name: 'shows published results after a final AI feedback failure', withResults: true },
    { name: 'omits the results area when there are no scores or answers', withResults: false },
  ])('$name', async ({ withResults }) => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/student/assignments/')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                id: 'assignment-1',
                title: '牙周问诊练习',
                difficulty: 'intermediate',
                duration_minutes: 20,
                opens_at: '2026-08-04T00:00:00Z',
                deadline_at: '2026-08-04T02:00:00Z',
                status: 'closed',
                feedback_released_at: '2026-08-04T03:00:00Z',
                attempt_status: 'completed',
                session_id: 'session-1',
              },
            ]),
            { status: 200 },
          ),
        )
      }
      if (url.endsWith('/student/sessions/session-1/feedback/')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              session_id: 'session-1',
              score: { automatic_score: 6, final_score: 7, scored_maximum: 8, maximum_score: 9, provisional: true },
              scoring_items: withResults ? [
                { code: 'score.final', label: '最终诊断', automatic_score: 0, teacher_score: 1, effective_score: 1, adjustment_reason: '诊断方向基本正确。', max_score: 3, decision: 'missed', effective_decision: 'partial', reason: '未命中标准诊断。', evidence_excerpt: '未明确', standard_answer: '慢性牙周炎' },
              ] : [],
              omissions: withResults ? [{ code: 'score.final', label: '最终诊断', reason: '未命中标准诊断。', standard_answer: '慢性牙周炎' }] : [],
              errors: [],
              feedback_summary: '发现 1 个遗漏项。',
              standard_diagnoses: withResults ? [{ type: 'final', name: '慢性牙周炎', supporting_evidence: [] }] : [],
              standard_tests: withResults ? [{ code: 'probe', name: '牙周探诊', result: '探诊深度增加', interpretation: '支持诊断' }] : [],
              physical_exam_result: { access_reason: 'feedback', findings_text: '牙龈红肿。', images: [], attachments: [] },
            }),
            { status: 200 },
          ),
        )
      }
      if (url.endsWith('/student/sessions/session-1/ai-feedback/')) {
        if (withResults) {
          return Promise.resolve(Response.json({ status: 'failed', items: [], error_code: 'invalid_feedback' }))
        }
        return Promise.resolve(new Response(null, { status: 204 }))
      }
      if (url.endsWith('/student/sessions/session-1/')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              ...session,
              status: 'completed',
              stage: 'completed',
              remaining_seconds: 0,
            }),
            { status: 200 },
          ),
        )
      }
      return Promise.reject(new Error(`unexpected request: ${url}`))
    })

    render(<StudentAssignments />)
    await waitFor(() => screen.getByRole('button', { name: '查看记录' }))
    fireEvent.click(screen.getByRole('button', { name: '查看记录' }))
    const examButton = await screen.findByRole('button', { name: '查看标准体格检查资料' })
    expect(within(screen.getByRole('region', { name: /专科检查/ })).getByRole('button')).toBe(examButton)
    expect(screen.queryByRole('heading', { name: '已提交' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: '查看教师已发布反馈' })).not.toBeInTheDocument()

    expect(screen.queryByRole('heading', { name: 'AI 带教评语' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /生成评语/ })).not.toBeInTheDocument()
    if (withResults) {
      expect(await screen.findByText('练习已提交。本次 AI 带教评语暂未生成。')).toBeInTheDocument()
      expect(screen.queryByRole('progressbar')).not.toBeInTheDocument()
      const results = screen.getByRole('region', { name: '已发布成绩与标准答案' })
      expect(within(results).getByText('7')).toBeInTheDocument()
      expect(within(results).getAllByText(/慢性牙周炎/).length).toBeGreaterThan(0)
      expect(within(results).getByText(/发现 1 个遗漏项/)).toBeInTheDocument()
      expect(within(results).queryByText('诊断方向基本正确。')).not.toBeInTheDocument()
    } else {
      expect(screen.queryByRole('region', { name: '已发布成绩与标准答案' })).not.toBeInTheDocument()
    }
  })
})
