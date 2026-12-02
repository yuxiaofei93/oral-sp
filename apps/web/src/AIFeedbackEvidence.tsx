import { type AIFeedbackItem } from './api/client'

export const aiFeedbackCategories = {
  strength: '做得好的地方',
  interview: '问诊过程',
  record: '病历记录',
  reasoning: '临床推理',
}

export function AIFeedbackEvidence({ item }: { item: AIFeedbackItem }) {
  return (
    <details className="ai-feedback-evidence">
      <summary>{item.sources.length ? '问诊或病历证据与教材出处' : '问诊或病历证据'}</summary>
      <ul>
        {item.evidence.map((evidence) => (
          <li key={evidence.label}>
            {evidence.id?.startsWith('turn:') ? (
              <a href={`#consultation-${evidence.id.replace(':', '-')}`}>{evidence.label}</a>
            ) : <strong>{evidence.label}</strong>}
            <span>{evidence.excerpt || '未填写'}</span>
          </li>
        ))}
        {item.sources.map((source) => (
          <li key={source.id}>
            <strong>{source.title} · 印刷第 {source.print_page} 页 · PDF 第 {source.pdf_page} 页</strong>
            <span>{source.sections.map((path) => path.join(' · ')).join(' / ')}</span>
            {source.excerpt && <>
              {source.table_or_figure && <span>图表附近的 OCR 文本，核对时请查看原页。</span>}
              <span className="ai-feedback-excerpt">{source.excerpt}</span>
            </>}
          </li>
        ))}
      </ul>
    </details>
  )
}
