import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { StartValues } from './start-values'

const vet = { 'calcom.event_type_id': '0', 'clinic.time_zone': '"Australia/Melbourne"' }

describe('StartValues (0.9.0: the vet template sets its Cal.com event type here)', () => {
  it('shows each initial value and edits its expression', () => {
    const onChange = vi.fn()
    render(
      <StartValues
        value={vet}
        variables={['calcom.event_type_id', 'clinic.time_zone']}
        onChange={onChange}
      />,
    )
    const input = screen.getByLabelText('calcom.event_type_id')
    expect(input).toHaveValue('0')
    fireEvent.change(input, { target: { value: '123456' } })
    expect(onChange).toHaveBeenLastCalledWith({ ...vet, 'calcom.event_type_id': '123456' })
  })

  it('removes a value', () => {
    const onChange = vi.fn()
    render(<StartValues value={vet} variables={[]} onChange={onChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'Remove clinic.time_zone' }))
    expect(onChange).toHaveBeenLastCalledWith({ 'calcom.event_type_id': '0' })
  })

  it('adds a value for a variable that has none yet', () => {
    const onChange = vi.fn()
    render(<StartValues value={{}} variables={['pet.name', 'caller.name']} onChange={onChange} />)
    fireEvent.change(screen.getByLabelText('Add an initial value'), { target: { value: 'caller.name' } })
    expect(onChange).toHaveBeenLastCalledWith({ 'caller.name': '' })
  })
})
