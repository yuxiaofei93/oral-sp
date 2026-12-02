import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { type AIFeedbackState, TeacherAssignment } from '../api/client'
import { TeacherAIFeedbackPanel } from '../AIFeedbackPanel'
import { TeacherResponses } from './TeacherResponses'

const assignment: TeacherAssignment = {
  id: 'assignment-1',
  title: '牙周问诊考试',
  case_version_id: 'version-1',
  class_group_id: 'class-1',
  case_title: '牙周病例',
  case_version_number: 1,
  class_code: 'CLASS-A',
  class_name: 'A 班',
  duration_minutes: 20,
  opens_at: '2026-08-04T00:00:00Z',
  deadline_at: '2026-08-04T01:00:00Z',
  status: 'closed',
  feedback_released_at: null,
  student_count: 1,
  not_started_count: 0,
  active_count: 0,
  submitted_count: 1,
  expired_count: 0,
  created_at: '2026-08-04T00:00:00Z',
}

describe('TeacherResponses', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it('shows final AI feedback and evidence to teachers as read-only', () => {
    const items: AIFeedbackState['items'] = [
      {
        category: 'interview', comment: '请追问发作时间。', needs_review: false,
        evidence: [{ id: 'turn:1', label: '第 1 条 · 学员', excerpt: '疼了多久？' }],
        sources: [],
      },
      {
        category: 'reasoning', comment: '教材依据需要核查。', needs_review: true,
        evidence: [{ label: '病历 · 诊断', excerpt: '待确诊' }],
        sources: [],
      },
    ]
    const initial: AIFeedbackState = {
      status: 'ready', items, error_code: '',
    }
    render(<TeacherAIFeedbackPanel sessionId="session-1" initial={initial} />)
    expect(screen.getByRole('link', { name: '第 1 条 · 学员' })).toHaveAttribute('href', '#consultation-turn-1')
    expect(screen.getByText('请追问发作时间。')).toBeInTheDocument()
    expect(screen.getByText('证据待补充')).toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('shows the consultation record and submits a teacher review', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/oral-sp/api/auth/csrf/')) {
        return Promise.resolve(new Response(JSON.stringify({ csrf_token: 'test-token' }), { status: 200 }))
      }
      if (url.endsWith('/session-1/reviews/')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'review-1', revision: 1, reviewer_id: 'teacher-1', reviewer_name: '教师甲',
              score_overrides: { 'fact:duration': { score: '1.00', reason: '追问深度不足' } },
              final_score: 7, scored_maximum: 8, maximum_score: 9,
              provisional: true, created_at: '2026-08-04T01:00:00Z',
            }),
            { status: 201 },
          ),
        )
      }
      if (url.endsWith('/assignment-1/responses/')) {
        return Promise.resolve(
          new Response(
            JSON.stringify([
              {
                student_id: 'student-1',
                display_name: '学生甲',
                email: 'student@example.com',
                attempt_status: 'completed',
                session_id: 'session-1',
                started_at: '2026-08-04T00:00:00Z',
                completed_at: '2026-08-04T00:10:00Z',
                elapsed_seconds: 600,
                score: { automatic_score: 8, final_score: 8, scored_maximum: 8, maximum_score: 9, provisional: true },
              },
            ]),
            { status: 200 },
          ),
        )
      }
      if (url.endsWith('/session-1/record/')) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              id: 'session-1',
              assignment_id: 'assignment-1',
              assignment_title: '牙周问诊考试',
              case_title: '牙周病例',
              patient_name: '陈女士',
              opening_statement: '医生您好。',
              status: 'completed',
              stage: 'completed',
              started_at: '2026-08-04T00:00:00Z',
              deadline_at: '2026-08-04T00:20:00Z',
              completed_at: '2026-08-04T00:10:00Z',
              remaining_seconds: 0,
              student_id: 'student-1',
              student_name: '学生甲',
              student_email: 'student@example.com',
              messages: [
                { id: 'm1', sequence: 1, role: 'student', content: '疼了多久？' },
                { id: 'm2', sequence: 2, role: 'patient', content: '三年了。' },
              ],
              case_draft: {
                chief_complaint: '牙龈疼痛约三年。',
                present_illness: '三年前开始反复牙龈疼痛。',
                past_history: '否认重大疾病史。',
                family_history: '无相关家族史。',
                diagnosis: '慢性牙周炎。',
                treatment: '完善牙周探诊。',
                medical_advice: '保持口腔卫生，按期复诊。',
              },
              case_draft_revision: 2,
              case_record: {
                chief_complaint: '牙龈疼痛约三年。',
                present_illness: '三年前开始反复牙龈疼痛。',
                past_history: '否认重大疾病史。',
                family_history: '无相关家族史。',
                specialty_exam: '牙龈红肿，探诊出血。',
                diagnosis: '慢性牙周炎。',
                treatment: '完善牙周探诊。',
                medical_advice: '保持口腔卫生，按期复诊。',
                submitted_at: '2026-08-04T00:10:00Z',
              },
              physical_exam_result: null,
              assessment: {
                automatic_score: 8,
                final_score: 8,
                scored_maximum: 8,
                maximum_score: 9,
                provisional: true,
                omissions: [],
                errors: [],
                feedback_summary: '自动规则评分覆盖 4 个评分项。',
                scoring_version: 'rules-v1',
                generated_at: '2026-08-04T00:10:00Z',
                scoring_items: [
                  {
                    code: 'fact:duration',
                    label: '病程三年',
                    dimension: 'history',
                    evaluation_method: 'teacher',
                    automatic_score: null,
                    teacher_score: null,
                    effective_score: null,
                    effective_decision: 'pending',
                    adjustment_reason: '',
                    max_score: 2,
                    decision: 'achieved',
                    evidence_excerpt: '学员：疼了多久？\n患者：三年了。',
                    standard_answer: '病程三年',
                    reason: '已覆盖事实点。',
                  },
                ],
              },
              latest_review: null,
              standard_diagnoses: [{ type: 'final', name: '慢性牙周炎', supporting_evidence: ['病程长'] }],
              standard_tests: [],
            }),
            { status: 200 },
          ),
        )
      }
      return Promise.reject(new Error(`unexpected request: ${url}`))
    })

    render(<TeacherResponses assignment={assignment} onClose={vi.fn()} />)
    await waitFor(() => screen.getByText('学生甲'))
    expect(screen.getByRole('columnheader', { name: '学员邮箱' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: '← 返回问诊任务' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: '班级统计' })).not.toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: '提交时间' })).toBeInTheDocument()
    expect(screen.getByRole('time')).toHaveAttribute('datetime', '2026-08-04T00:10:00Z')
    expect(screen.queryByRole('link', { name: '导出 CSV' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: '查看练习记录' }))

    await waitFor(() => expect(screen.getByRole('heading', { name: '学生甲的练习记录' })).toBeInTheDocument())
    expect(screen.getByText('疼了多久？')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '病例记录' })).toBeInTheDocument()
    expect(screen.getByText('牙龈疼痛约三年。')).toBeInTheDocument()
    expect(screen.getByText('牙龈红肿，探诊出血。')).toBeInTheDocument()
    expect(screen.getByText('慢性牙周炎。')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: '评分与证据' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: '病例标准答案' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '成绩复核' })).toBeInTheDocument()
    expect(screen.queryByText('教师评语')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('复核分数'), { target: { value: '1' } })
    fireEvent.change(screen.getByLabelText('改分理由（改分时必填）'), { target: { value: '追问深度不足' } })
    const saveButton = screen.getByRole('button', { name: '保存复核版本' })
    expect(saveButton).toHaveClass('button')
    fireEvent.click(saveButton)

    await waitFor(() => {
      const reviewCall = fetchMock.mock.calls.find(([input]) => String(input).endsWith('/session-1/reviews/'))
      expect(reviewCall).toBeDefined()
      expect(JSON.parse(String(reviewCall?.[1]?.body))).toEqual({
        scores: [{ code: 'fact:duration', score: 1, reason: '追问深度不足' }],
      })
    })
  })
})
