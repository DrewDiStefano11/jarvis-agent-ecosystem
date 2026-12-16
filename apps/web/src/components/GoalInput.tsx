import type { ComponentProps } from 'react'

export function GoalInput(props: ComponentProps<'textarea'>) {
  return (
    <textarea
      id="goal-request"
      aria-label="Describe your goal"
      aria-describedby="submission-scope"
      maxLength={2000}
      {...props}
    />
  )
}
