import { lazy, Suspense, useState } from 'react'
import type { PlanningResult } from '../types/runtime'

const ResultMarkdown = lazy(() => import('./ResultMarkdown'))

export function PlanningOutput({ result, compact = false }: { result: PlanningResult; compact?: boolean }) {
  const [formatted, setFormatted] = useState(false)
  const [feedback, setFeedback] = useState('')
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(JSON.stringify(result, null, 2))
      setFeedback('Copied result JSON')
    } catch {
      setFeedback('Copy unavailable. Select the text to copy it manually.')
    }
  }
  const renderText = (text: string) => formatted
    ? <Suspense fallback={<p>{text}</p>}><ResultMarkdown text={text}/></Suspense>
    : <p>{text}</p>
  const detailsBody = (
    <>
      <section><h3>Analysis</h3>{renderText(result.analysis)}</section>
      <section><h3>Risks</h3>{result.risks.length ? result.risks.map((risk, index) => <article key={index}><h4>{risk.title} · {risk.severity}</h4>{renderText(risk.description)}<p><strong>Mitigation:</strong> {risk.mitigation}</p></article>) : <p>No risks were reported by this result.</p>}</section>
      <div className="result-evidence"><section><h3>Model assumptions</h3>{result.assumptions.length ? <ul>{result.assumptions.map((text, index) => <li key={index}>{text}</li>)}</ul> : <p>No assumptions were reported.</p>}</section></div>
    </>
  )
  return <div className="planning-output">
    <div className="output-tools">
      <button type="button" className="secondary" aria-pressed={formatted} onClick={() => setFormatted(!formatted)}>
        {formatted ? 'Show original text' : 'Format Markdown'}
      </button>
      <button type="button" className="secondary" onClick={() => void copy()}>Copy result JSON</button>
      <span role="status">{feedback}</span>
    </div>
    {formatted && <p>Formatted preview hides destinations and images. Check original text before review.</p>}
    <div className="result-summary">{renderText(result.summary)}</div>
    {result.missingInformation.length > 0 && <section>
      <h3>Missing information reported by the model</h3>
      <ul>{result.missingInformation.map((text, index) => <li key={index}>{text}</li>)}</ul>
    </section>}
    <section><h3>Recommendations <span>{result.recommendations.length}</span></h3>{result.recommendations.length
      ? <ol className="result-recommendations">{result.recommendations.map((item, index) => <li key={index}><div><h4>{item.title}</h4><span>{item.priority} priority</span></div>{renderText(item.description)}</li>)}</ol>
      : <p>No recommendations were reported.</p>}</section>
    {compact
      ? (
        <details className="result-provenance">
          <summary>Full analysis, risks &amp; assumptions ({result.risks.length} risks · {result.assumptions.length} assumptions)</summary>
          {detailsBody}
        </details>
      )
      : detailsBody}
  </div>
}
