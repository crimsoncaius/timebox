import { useState } from 'react'

export type Question = {
  kind: 'single' | 'multiple' | 'rank' | 'text' | 'time' | 'date' | 'duration'
  prompt: string
  options: string[]
  recommended?: string | null
}

export function AssistantQuestion({ question, reply }: { question: Question, reply: (answer: string) => void }) {
  const [selected, setSelected] = useState<string[]>([])
  const [value, setValue] = useState('')
  const { kind, options, recommended } = question
  const rank = kind === 'rank'
  const multiple = rank || kind === 'multiple'
  const duration = kind === 'duration'
  return <div className="assistant-options" role="group" aria-label={question.prompt}>
    {rank && <span>Choose in priority order. Select again to remove.</span>}
    {options.map(option => {
      const chosen = selected.includes(option)
      return <button type="button" key={option} aria-pressed={multiple ? chosen : undefined}
        onClick={() => multiple ? setSelected(chosen ? selected.filter(item => item !== option) : [...selected, option]) : reply(option)}>
        {chosen && (rank ? (selected.indexOf(option) + 1) + '. ' : '✓ ')}
        {option}{recommended === option && ' (recommended)'}
      </button>
    })}
    {multiple && <button type="button" disabled={!selected.length || (rank && selected.length !== options.length)}
      onClick={() => reply(selected.join(rank ? ' > ' : ', '))}>Send selection</button>}
    {(duration || kind === 'date' || kind === 'time') && <form onSubmit={event => {
      event.preventDefault()
      if (value) reply(duration ? value + ' minutes' : value)
    }}>
      <label>{duration ? 'Minutes' : kind === 'date' ? 'Date' : 'Time'}
        <input type={duration ? 'number' : kind} min={duration ? 1 : undefined} required value={value}
          onChange={event => setValue(event.target.value)} />
      </label>
      <button disabled={!value}>Send answer</button>
    </form>}
    <div>
      <button type="button" onClick={() => reply('Skip this question')}>Skip</button>
      <button type="button" onClick={() => reply('Cancel request')}>Cancel request</button>
    </div>
  </div>
}
