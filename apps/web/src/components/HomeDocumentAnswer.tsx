import { Link } from 'react-router-dom'
import { documentLocation, type DocumentAnswer } from '../api/documents'

export function HomeDocumentAnswer({ answer, project }: { answer: DocumentAnswer; project?: string | null }) {
  return <div className="home-document-answer">
    {answer.blocks.map((block, index) => <div key={index}>
      <p>{block.text}</p>
      <ul aria-label="Citations">
        {block.citations.map(number => {
          const source = answer.evidence[number - 1]
          if (!source) return null
          const query = new URLSearchParams({ document: source.documentId, passage: String(source.segment) })
          if (project) query.set('project', project)
          return <li key={number}>
            <Link to={`/library/documents?${query}`}>{source.fileName} · {documentLocation(source)}</Link>
            <details><summary>Source excerpt</summary><p>{source.text}</p></details>
          </li>
        })}
      </ul>
    </div>)}
    {answer.warnings.length > 0 && <ul aria-label="Evidence limits">
      {answer.warnings.map((warning, index) => <li key={index}>{warning}</li>)}
    </ul>}
  </div>
}
