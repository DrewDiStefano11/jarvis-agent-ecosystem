import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

// Model output is untrusted. Preserve link text, never navigate or load media.
export default function ResultMarkdown({ text }: { text: string }) {
  return <div className="result-markdown">
    <Markdown remarkPlugins={[remarkGfm]} components={{
      a: ({ children }) => <span>{children}</span>,
      img: ({ alt }) => <span>{alt || 'Image omitted'}</span>,
      table: ({ children }) => <div className="result-table" role="region" aria-label="Result table" tabIndex={0}>
        <table>{children}</table>
      </div>,
      h1: ({ children }) => <h4>{children}</h4>,
      h2: ({ children }) => <h4>{children}</h4>,
      h3: ({ children }) => <h4>{children}</h4>,
    }}>{text}</Markdown>
  </div>
}
