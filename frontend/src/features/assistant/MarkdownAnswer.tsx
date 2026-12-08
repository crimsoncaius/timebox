import { memo } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

export const MarkdownAnswer = memo(function MarkdownAnswer({ answer }: { answer: string }) {
  return <div className="assistant-answer">
    <Markdown skipHtml disallowedElements={['img']} remarkPlugins={[remarkGfm]} components={{
      table: ({ children }) => <div className="assistant-answer-table"><table>{children}</table></div>,
    }}>{answer}</Markdown>
  </div>
})
