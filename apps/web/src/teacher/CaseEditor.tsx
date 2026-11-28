import { useNavigationSave } from '../navigation'
import { ChangeEvent, ReactNode, useEffect, useRef, useState } from 'react'

import {
  ApiError,
  CaseDraft,
  CaseFact,
  deletePhysicalExamAsset,
  publishCase,
  saveCaseDraft,
  uploadPhysicalExamAsset,
} from '../api/client'

const editorSections = [
  { id: 'basic-info', label: '基础信息' },
  { id: 'patient-prompt', label: '患者表达风格' },
  { id: 'patient-facts', label: '病情信息' },
  { id: 'physical-exam', label: '口腔体格检查' },
  { id: 'patient-follow-up', label: '检查后患者提问' },
]

const AUTO_SAVE_DELAY_MS = 500

type SaveStatus = 'saved' | 'dirty' | 'saving' | 'error'

const emptyFact = (facts: CaseFact[]): CaseFact => {
  const nextCodeNumber = facts.reduce((maximum, fact) => {
    const match = /^fact\.(\d+)$/.exec(fact.code)
    return match ? Math.max(maximum, Number(match[1])) : maximum
  }, 0) + 1
  const nextDisplayOrder = facts.reduce(
    (maximum, fact) => Math.max(maximum, fact.display_order),
    -1,
  ) + 1

  return {
    code: `fact.${nextCodeNumber}`,
    standard_fact: '',
    patient_expression: '',
    disclosure_mode: 'on_question',
    certainty: 'certain',
    teacher_notes: '',
    display_order: nextDisplayOrder,
  }
}

function moveStringItem(items: string[], index: number, offset: number): string[] {
  const target = index + offset
  if (target < 0 || target >= items.length) return items
  const updated = [...items]
  const current = updated[index]
  updated[index] = updated[target]
  updated[target] = current
  return updated
}

function EditorCard({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section className="editor-card" id={id}>
      <h3>{title}</h3>
      {children}
    </section>
  )
}

type Props = {
  initialDraft: CaseDraft
  onClose: () => void
}

export function CaseEditor({ initialDraft, onClose }: Props) {
  const [draft, setDraft] = useState(initialDraft)
  const [revision, setRevision] = useState(0)
  const [saveStatus, setSaveStatus] = useState<SaveStatus>('saved')
  const [publishing, setPublishing] = useState(false)
  const [publishedVersion, setPublishedVersion] = useState<number | null>(null)
  const [mediaBusy, setMediaBusy] = useState(false)
  const [mediaConfirmed, setMediaConfirmed] = useState(false)
  const [error, setError] = useState('')
  const draftRef = useRef(initialDraft)
  const revisionRef = useRef(0)
  const savedRevisionRef = useRef(0)
  const serverUpdatedAtRef = useRef(initialDraft.updated_at)
  const saveInFlightRef = useRef<Promise<boolean> | null>(null)
  const autoSaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useNavigationSave(persistLatestDraft, () => savedRevisionRef.current < revisionRef.current)

  function updateDraft(updater: (current: CaseDraft) => CaseDraft) {
    const updated = updater(draftRef.current)
    const nextRevision = revisionRef.current + 1
    draftRef.current = updated
    revisionRef.current = nextRevision
    setDraft(updated)
    setRevision(nextRevision)
    setSaveStatus('dirty')
    setPublishedVersion(null)
    setError('')
  }

  function setField<K extends keyof CaseDraft>(field: K, value: CaseDraft[K]) {
    updateDraft((current) => ({ ...current, [field]: value }))
  }

  function setProfile(field: keyof CaseDraft['patient_profile'], value: string | number | null) {
    updateDraft((current) => ({
      ...current,
      patient_profile: { ...current.patient_profile, [field]: value },
    }))
  }

  function setPhysicalExam(
    field: 'findings_text' | 'consent_text',
    value: string,
  ) {
    updateDraft((current) => ({
      ...current,
      physical_exam: { ...current.physical_exam, [field]: value },
    }))
  }

  function setPatientPromptMode(mode: CaseDraft['patient_prompt_mode']) {
    updateDraft((current) => ({
      ...current,
      patient_prompt_mode: mode,
      patient_prompt: mode === 'custom' ? current.default_patient_prompt : '',
      effective_patient_prompt: current.default_patient_prompt,
    }))
  }

  function setPatientPrompt(value: string) {
    updateDraft((current) => ({
      ...current,
      patient_prompt: value,
      effective_patient_prompt: value,
    }))
  }

  function setPatientFollowUpMode(mode: CaseDraft['patient_follow_up_mode']) {
    updateDraft((current) => {
      const questions = mode === 'custom' ? [...current.default_patient_follow_up_questions] : []
      const closingText = mode === 'custom' ? current.default_patient_follow_up_closing_text : ''
      return {
        ...current,
        patient_follow_up_mode: mode,
        patient_follow_up_questions: questions,
        patient_follow_up_closing_text: closingText,
        effective_patient_follow_up_questions: mode === 'disabled' ? [] : questions.length > 0
          ? questions
          : current.default_patient_follow_up_questions,
        effective_patient_follow_up_closing_text: mode === 'disabled' ? '' : closingText
          || current.default_patient_follow_up_closing_text,
      }
    })
  }

  function setPatientFollowUpQuestions(questions: string[]) {
    updateDraft((current) => ({
      ...current,
      patient_follow_up_questions: questions,
      effective_patient_follow_up_questions: questions,
    }))
  }

  function setPatientFollowUpClosingText(value: string) {
    updateDraft((current) => ({
      ...current,
      patient_follow_up_closing_text: value,
      effective_patient_follow_up_closing_text: value,
    }))
  }

  function draftPayload(source: CaseDraft): Partial<CaseDraft> {
    return {
      title_internal: source.title_internal,
      difficulty: source.difficulty,
      is_exam_mode: source.is_exam_mode,
      time_limit_minutes: source.time_limit_minutes,
      enabled_stages: source.enabled_stages,
      patient_prompt_mode: source.patient_prompt_mode,
      patient_prompt: source.patient_prompt,
      patient_follow_up_mode: source.patient_follow_up_mode,
      patient_follow_up_questions: source.patient_follow_up_questions,
      patient_follow_up_closing_text: source.patient_follow_up_closing_text,
      patient_profile: source.patient_profile,
      physical_exam: source.physical_exam,
      facts: source.facts.map((fact) => ({
        ...fact,
        patient_expression: fact.standard_fact,
      })),
      tests: source.tests,
      diagnosis_rules: source.diagnosis_rules,
      scoring_items: source.scoring_items,
    }
  }

  async function persistLatestDraft(): Promise<boolean> {
    if (saveInFlightRef.current) {
      const inFlight = saveInFlightRef.current
      const result = await inFlight
      if (result && savedRevisionRef.current < revisionRef.current) return persistLatestDraft()
      return result
    }
    if (savedRevisionRef.current >= revisionRef.current) return true

    const operation = (async () => {
      setError('')
      while (savedRevisionRef.current < revisionRef.current) {
        setSaveStatus('saving')
        const snapshot = draftRef.current
        const snapshotRevision = revisionRef.current
        try {
          const updated = await saveCaseDraft(snapshot.case_id, {
            ...draftPayload(snapshot),
            expected_updated_at: serverUpdatedAtRef.current,
          })
          serverUpdatedAtRef.current = updated.updated_at
          savedRevisionRef.current = snapshotRevision
          const current = { ...draftRef.current, updated_at: updated.updated_at }
          draftRef.current = current
          setDraft(current)
        } catch (requestError: unknown) {
          setSaveStatus('error')
          setError(requestError instanceof ApiError ? requestError.message : '自动保存失败，请稍后重试。')
          return false
        }
      }
      setSaveStatus('saved')
      return true
    })()

    saveInFlightRef.current = operation
    try {
      return await operation
    } finally {
      if (saveInFlightRef.current === operation) saveInFlightRef.current = null
    }
  }

  useEffect(() => {
    if (mediaBusy || revision === 0 || savedRevisionRef.current >= revision) return undefined
    const timer = setTimeout(() => {
      autoSaveTimerRef.current = null
      void persistLatestDraft()
    }, AUTO_SAVE_DELAY_MS)
    autoSaveTimerRef.current = timer
    return () => {
      clearTimeout(timer)
      if (autoSaveTimerRef.current === timer) autoSaveTimerRef.current = null
    }
  }, [mediaBusy, revision])

  function clearAutoSaveTimer() {
    if (!autoSaveTimerRef.current) return
    clearTimeout(autoSaveTimerRef.current)
    autoSaveTimerRef.current = null
  }

  async function handleClose() {
    clearAutoSaveTimer()
    if (await persistLatestDraft()) onClose()
  }

  async function handlePublish() {
    clearAutoSaveTimer()
    setPublishing(true)
    setPublishedVersion(null)
    setError('')
    try {
      if (!await persistLatestDraft()) return
      const { version } = await publishCase(draftRef.current.case_id)
      setPublishedVersion(version.version_number)
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '病例发布失败，请稍后重试。')
    } finally {
      setPublishing(false)
    }
  }

  function mergeServerMedia(updated: CaseDraft) {
    serverUpdatedAtRef.current = updated.updated_at
    const current = {
      ...draftRef.current,
      updated_at: updated.updated_at,
      physical_exam: {
        ...draftRef.current.physical_exam,
        images: updated.physical_exam.images,
        attachments: updated.physical_exam.attachments,
      },
    }
    draftRef.current = current
    setDraft(current)
    setPublishedVersion(null)
    if (savedRevisionRef.current >= revisionRef.current) setSaveStatus('saved')
  }

  async function handleAssetUpload(
    event: ChangeEvent<HTMLInputElement>,
    kind: 'image' | 'attachment',
  ) {
    const input = event.currentTarget
    const files = Array.from(input.files ?? [])
    input.value = ''
    if (files.length === 0) return
    if (!mediaConfirmed) {
      setError('上传前请确认资料已获授权并完成脱敏。')
      return
    }
    clearAutoSaveTimer()
    setMediaBusy(true)
    if (saveInFlightRef.current) await saveInFlightRef.current
    setError('')
    try {
      for (const file of files) {
        const updated = await uploadPhysicalExamAsset(draftRef.current.case_id, {
          file,
          kind,
          deidentified_confirmed: true,
          expected_updated_at: serverUpdatedAtRef.current,
        })
        mergeServerMedia(updated)
      }
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '文件上传失败。')
    } finally {
      setMediaBusy(false)
    }
  }

  async function handleAssetDelete(assetId: number) {
    clearAutoSaveTimer()
    setMediaBusy(true)
    if (saveInFlightRef.current) await saveInFlightRef.current
    setError('')
    try {
      const updated = await deletePhysicalExamAsset(
        draftRef.current.case_id,
        assetId,
        serverUpdatedAtRef.current,
      )
      mergeServerMedia(updated)
    } catch (requestError: unknown) {
      setError(requestError instanceof ApiError ? requestError.message : '文件删除失败。')
    } finally {
      setMediaBusy(false)
    }
  }

  const saveStateText = publishing
    ? '正在发布…'
    : saveStatus === 'saving'
      ? '正在自动保存…'
      : saveStatus === 'dirty'
        ? '修改将在片刻后自动保存'
        : saveStatus === 'error'
          ? '自动保存失败'
          : publishedVersion !== null
            ? `病例已发布 v${publishedVersion}`
            : '已自动保存'

  return (
    <section className="case-editor" aria-labelledby="case-editor-title">
      <header className="case-editor__header">
        <div>
          <button className="text-button" type="button" onClick={() => void handleClose()} disabled={publishing || mediaBusy}>
            ← 返回病例列表
          </button>
          <p className="eyebrow">{draft.case_code} · 草稿</p>
          <h2 id="case-editor-title">{draft.title_internal}</h2>
        </div>
      </header>

      <div className="case-editor__floating-save">
        <div>
          <span className="save-state" aria-live="polite">{saveStateText}</span>
          {error && <p className="form-error" role="alert">{error}</p>}
        </div>
        <button className="button" type="button" onClick={() => void handlePublish()} disabled={publishing || mediaBusy}>
          发布病例
        </button>
      </div>

      <div className="case-editor__layout" inert={publishing}>
        <nav className="editor-steps" aria-label="病例编辑导航">
          <p>病例结构</p>
          {editorSections.map((section, index) => (
            <a key={section.id} href={`#${section.id}`}>
              <span>{index + 1}</span>
              {section.label}
            </a>
          ))}
        </nav>

        <div className="editor-content">
          <EditorCard id="basic-info" title="基础信息">
            <div className="form-grid">
              <label>
                病例名称（仅教师可见）
                <input value={draft.title_internal} onChange={(event) => setField('title_internal', event.target.value)} />
              </label>
              <label>
                考试限时（分钟）
                <input
                  type="number"
                  min={1}
                  max={240}
                  value={draft.time_limit_minutes}
                  onChange={(event) => setField('time_limit_minutes', Number(event.target.value))}
                />
              </label>
              <label>
                化名
                <input value={draft.patient_profile.display_name} onChange={(event) => setProfile('display_name', event.target.value)} />
              </label>
              <label>
                年龄
                <input
                  type="number"
                  min={0}
                  max={120}
                  value={draft.patient_profile.age ?? ''}
                  onChange={(event) => setProfile('age', event.target.value ? Number(event.target.value) : null)}
                />
              </label>
              <label>
                性别
                <select value={draft.patient_profile.sex} onChange={(event) => setProfile('sex', event.target.value)}>
                  <option value="unspecified">未说明</option>
                  <option value="female">女</option>
                  <option value="male">男</option>
                  <option value="other">其他</option>
                </select>
              </label>
              <label>
                职业
                <input value={draft.patient_profile.occupation} onChange={(event) => setProfile('occupation', event.target.value)} />
              </label>
              <label className="form-grid__wide">
                患者开场白(必填)
                <textarea
                  rows={4}
                  value={draft.patient_profile.opening_statement}
                  onChange={(event) => setProfile('opening_statement', event.target.value)}
                />
              </label>
            </div>
          </EditorCard>

          <EditorCard id="patient-prompt" title="AI 患者表达风格">
            <p className="section-help">
              这里只调整患者的语气、情绪、配合程度和回答习惯。事实边界、安全规则和输出格式由系统固定管理。
            </p>
            <div className="form-grid">
              <label>
                表达风格来源
                <select
                  value={draft.patient_prompt_mode}
                  onChange={(event) => setPatientPromptMode(event.target.value as CaseDraft['patient_prompt_mode'])}
                >
                  <option value="default">默认风格</option>
                  <option value="custom">当前病例自定义</option>
                </select>
              </label>
              <label className="form-grid__wide">
                患者表达风格
                <textarea
                  aria-label="患者表达风格"
                  rows={12}
                  maxLength={8000}
                  readOnly={draft.patient_prompt_mode === 'default'}
                  value={draft.patient_prompt_mode === 'default'
                    ? draft.default_patient_prompt
                    : draft.patient_prompt}
                  onChange={(event) => setPatientPrompt(event.target.value)}
                />
                <small>
                  {draft.patient_prompt_mode === 'default'
                    ? '当前病例跟随默认风格；默认风格更新后，草稿会使用新内容。'
                    : `${draft.patient_prompt.length} / 8000 字；仅影响当前病例。`}
                </small>
              </label>
            </div>
          </EditorCard>

          <EditorCard id="patient-facts" title={`患者信息 [${draft.facts.length}点]`}>
            <div className="repeat-list">
              {draft.facts.map((fact, index) => (
                <article className="repeat-item" key={fact.id ?? `fact-${index}`}>
                  <div className="repeat-item__header">
                    <strong>信息点 {index + 1}</strong>
                    <button type="button" onClick={() => setField('facts', draft.facts.filter((_, itemIndex) => itemIndex !== index))}>
                      删除
                    </button>
                  </div>
                  <div className="form-grid">
                    <label className="form-grid__wide">
                      内容
                      <textarea
                        aria-label="内容"
                        rows={3}
                        value={fact.standard_fact}
                        onChange={(event) => setField('facts', draft.facts.map((item, itemIndex) => itemIndex === index ? {
                          ...item,
                          standard_fact: event.target.value,
                          patient_expression: event.target.value,
                        } : item))}
                      />
                      <small>填写患者病情相关信息，AI 会在问诊中以患者口吻自然表达。</small>
                    </label>
                    <label>
                      披露方式
                      <select value={fact.disclosure_mode} onChange={(event) => setField('facts', draft.facts.map((item, itemIndex) => itemIndex === index ? { ...item, disclosure_mode: event.target.value } : item))}>
                        <option value="active">主动披露</option>
                        <option value="on_question">被问到后披露</option>
                        <option value="never">禁止患者披露</option>
                      </select>
                    </label>
                    <label>
                      患者确定程度
                      <select value={fact.certainty} onChange={(event) => setField('facts', draft.facts.map((item, itemIndex) => itemIndex === index ? { ...item, certainty: event.target.value } : item))}>
                        <option value="certain">确定</option>
                        <option value="vague">模糊</option>
                        <option value="forgotten">记不清</option>
                        <option value="not_understood">不理解</option>
                      </select>
                    </label>
                  </div>
                </article>
              ))}
            </div>
            <button className="button button--secondary" type="button" onClick={() => setField('facts', [...draft.facts, emptyFact(draft.facts)])}>
              添加事实信息点
            </button>
          </EditorCard>

          <EditorCard id="physical-exam" title="口腔体格检查">
            <p className="section-help">
              学生在问诊中主动申请检查后，系统会释放以下所见。文字所见是病例发布必填项。
            </p>
            <div className="form-grid">
              <label className="form-grid__wide">
                口腔体格检查所见(必填)
                <textarea
                  rows={6}
                  value={draft.physical_exam.findings_text}
                  onChange={(event) => setPhysicalExam('findings_text', event.target.value)}
                  placeholder="例如：右下后牙区牙龈红肿，局部可见瘘管……"
                />
              </label>
              <label className="form-grid__wide">
                患者同意检查时的回复
                <input
                  maxLength={500}
                  value={draft.physical_exam.consent_text}
                  onChange={(event) => setPhysicalExam('consent_text', event.target.value)}
                />
              </label>
            </div>
            <div className="physical-exam-media">
              <label className="checkbox-field physical-exam-media__confirmation">
                <input
                  type="checkbox"
                  checked={mediaConfirmed}
                  onChange={(event) => setMediaConfirmed(event.target.checked)}
                />
                我确认上传资料已获授权并完成脱敏
              </label>
              <div className="physical-exam-media__uploaders">
                <label className={`button button--secondary ${mediaBusy ? 'is-disabled' : ''}`}>
                  添加检查图片
                  <input
                    type="file"
                    accept="image/jpeg,image/png,image/webp"
                    multiple
                    disabled={mediaBusy}
                    onChange={(event) => void handleAssetUpload(event, 'image')}
                  />
                </label>
                <label className={`button button--secondary ${mediaBusy ? 'is-disabled' : ''}`}>
                  添加其它附件
                  <input
                    type="file"
                    multiple
                    disabled={mediaBusy}
                    onChange={(event) => void handleAssetUpload(event, 'attachment')}
                  />
                </label>
                <small>单个文件不超过 10 MB；图片可预览，其它附件仅供下载。</small>
              </div>
              {draft.physical_exam.images.length > 0 && (
                <div className="physical-exam-media__images">
                  {draft.physical_exam.images.map((asset) => (
                    <article key={asset.id}>
                      <img src={asset.content_url} alt={asset.filename} />
                      <span title={asset.filename}>{asset.filename}</span>
                      <button type="button" disabled={mediaBusy} onClick={() => void handleAssetDelete(asset.id)}>删除</button>
                    </article>
                  ))}
                </div>
              )}
              {draft.physical_exam.attachments.length > 0 && (
                <div className="physical-exam-media__attachments">
                  {draft.physical_exam.attachments.map((asset) => (
                    <article key={asset.id}>
                      <a href={asset.content_url} download>{asset.filename}</a>
                      <button type="button" disabled={mediaBusy} onClick={() => void handleAssetDelete(asset.id)}>删除</button>
                    </article>
                  ))}
                </div>
              )}
            </div>
          </EditorCard>

          <EditorCard id="patient-follow-up" title="检查后患者提问">
            <div className="patient-follow-up-config">
              <p className="section-help">
                该对话会在首次完成体格检查后触发，但与体格检查内容分别配置。AI 会读取完整会话，跳过医生已经说明的主题，并自然生成下一个追问或收尾；学生回答只保存为问诊记录，不做 AI 评分。
              </p>
              <div className="form-grid">
                <label>
                  追问主题来源
                  <select
                    value={draft.patient_follow_up_mode}
                    onChange={(event) => setPatientFollowUpMode(
                      event.target.value as CaseDraft['patient_follow_up_mode'],
                    )}
                  >
                    <option value="default">跟随系统默认</option>
                    <option value="custom">当前病例自定义</option>
                    <option value="disabled">关闭</option>
                  </select>
                </label>
              </div>
              {draft.patient_follow_up_mode === 'default' && (
                <div>
                  <ol>
                    {draft.default_patient_follow_up_questions.map((question, index) => (
                      <li key={`default-follow-up-${index}`}>{question}</li>
                    ))}
                  </ol>
                  <p><strong>收尾：</strong>{draft.default_patient_follow_up_closing_text}</p>
                  <small>系统默认内容更新后，草稿会使用新内容；发布时保存当前快照。</small>
                </div>
              )}
              {draft.patient_follow_up_mode === 'custom' && (
                <>
                  <div className="repeat-list">
                    {draft.patient_follow_up_questions.map((question, index) => (
                      <article className="repeat-item" key={`case-follow-up-${index}`}>
                        <div className="repeat-item__header">
                          <strong>追问主题 {index + 1}</strong>
                          <div>
                            <button type="button" disabled={index === 0} onClick={() => setPatientFollowUpQuestions(moveStringItem(draft.patient_follow_up_questions, index, -1))}>上移</button>
                            <button type="button" disabled={index === draft.patient_follow_up_questions.length - 1} onClick={() => setPatientFollowUpQuestions(moveStringItem(draft.patient_follow_up_questions, index, 1))}>下移</button>
                            <button type="button" disabled={draft.patient_follow_up_questions.length === 1} onClick={() => setPatientFollowUpQuestions(draft.patient_follow_up_questions.filter((_, itemIndex) => itemIndex !== index))}>删除</button>
                          </div>
                        </div>
                        <input
                          aria-label={`病例追问主题 ${index + 1}`}
                          maxLength={500}
                          value={question}
                          onChange={(event) => setPatientFollowUpQuestions(
                            draft.patient_follow_up_questions.map((item, itemIndex) => (
                              itemIndex === index ? event.target.value : item
                            )),
                          )}
                        />
                      </article>
                    ))}
                  </div>
                  <button className="button button--secondary" type="button" onClick={() => setPatientFollowUpQuestions([...draft.patient_follow_up_questions, ''])}>
                    添加追问主题
                  </button>
                  <div className="form-grid">
                    <label className="form-grid__wide">
                      最后一项回答后的收尾语
                      <input
                        aria-label="病例主动问答收尾语"
                        maxLength={500}
                        value={draft.patient_follow_up_closing_text}
                        onChange={(event) => setPatientFollowUpClosingText(event.target.value)}
                      />
                    </label>
                  </div>
                </>
              )}
              {draft.patient_follow_up_mode === 'disabled' && (
                <small>当前病例完成体格检查后，患者不会主动发起询问。</small>
              )}
            </div>
          </EditorCard>

        </div>
      </div>
    </section>
  )
}
