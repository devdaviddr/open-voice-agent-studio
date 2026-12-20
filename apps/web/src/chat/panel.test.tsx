import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { Panel } from './panel'

describe('panel', () => {
  it('shows an empty state when there is nothing to show (live-chat AC-8)', () => {
    render(<Panel cards={[]} onChoice={vi.fn()} />)
    expect(screen.getByText('Things the agent finds or needs will show up here.')).toBeInTheDocument()
  })

  it('lists what the agent knows from the details card (AC-8)', () => {
    render(
      <Panel
        cards={[
          {
            id: 1,
            kind: 'details',
            items: [
              { name: 'symptom', value: 'limping' },
              { name: 'breed', value: 'collie' },
            ],
          },
        ]}
        onChoice={vi.fn()}
      />,
    )
    const card = screen.getByRole('region', { name: 'What I know so far' })
    expect(screen.getByText('symptom')).toBeInTheDocument()
    expect(screen.getByText('limping')).toBeInTheDocument()
    expect(screen.getByText('breed')).toBeInTheDocument()
    expect(card).toHaveTextContent('collie')
  })

  it('states a tool as running, done or failed (AC-8)', () => {
    render(
      <Panel
        cards={[
          { id: 1, kind: 'tool', callId: 'c1', name: 'search_records', status: 'running', summary: '' },
          {
            id: 2,
            kind: 'tool',
            callId: 'c2',
            name: 'book_slot',
            status: 'done',
            summary: 'booked for Tuesday',
          },
          { id: 3, kind: 'tool', callId: 'c3', name: 'read_file', status: 'failed', summary: '' },
        ]}
        onChoice={vi.fn()}
      />,
    )
    expect(screen.getByRole('region', { name: 'search_records' })).toHaveTextContent('Running…')
    expect(screen.getByRole('region', { name: 'book_slot' })).toHaveTextContent('booked for Tuesday')
    expect(screen.getByRole('region', { name: 'read_file' })).toHaveTextContent('Failed')
  })

  it('marks only the newest card as current (AC-8)', () => {
    render(
      <Panel
        cards={[
          { id: 1, kind: 'knowledge', query: 'vaccines', sources: ['Handbook'] },
          { id: 2, kind: 'details', items: [{ name: 'symptom', value: 'limping' }] },
        ]}
        onChoice={vi.fn()}
      />,
    )
    const newest = screen.getByRole('region', { name: 'From your documents' })
    const older = screen.getByRole('region', { name: 'What I know so far' })
    expect(newest).toHaveAttribute('aria-current', 'true')
    expect(older).not.toHaveAttribute('aria-current')
  })

  it('offers each choice as a button that sends the text back (live-chat AC-10)', () => {
    const onChoice = vi.fn()
    render(
      <Panel
        cards={[
          {
            id: 1,
            kind: 'shown',
            card: { kind: 'choices', title: 'Which clinic?', options: ['North', 'South'] },
          },
        ]}
        onChoice={onChoice}
      />,
    )
    const card = screen.getByRole('region', { name: 'Which clinic?' })
    const buttons = card.querySelectorAll('button')
    expect(buttons).toHaveLength(2)
    fireEvent.click(buttons[1])
    expect(onChoice).toHaveBeenCalledWith('South')
  })

  it('prints notice text as plain text, never as HTML (live-chat AC-9)', () => {
    render(
      <Panel
        cards={[{ id: 1, kind: 'shown', card: { kind: 'notice', title: 'Note', text: '<b>x</b>' } }]}
        onChoice={vi.fn()}
      />,
    )
    const card = screen.getByRole('region', { name: 'Note' })
    expect(screen.getByText('<b>x</b>')).toBeInTheDocument()
    expect(card.querySelector('b')).toBeNull()
  })
})
