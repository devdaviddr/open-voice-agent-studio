import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Bot } from 'lucide-react'
import { scenariosQuery } from '@/api/evals'
import { callerVoice } from '@/api/simulated-caller'
import { voicesQuery } from '@/api/tts'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'

/** What "Simulate a caller" plays: a scenario's scripted turns in one caller voice (FR-9, FR-10). */
export type SimulateCallerChoice = { scenarioName: string; turns: string[]; voice: string }

const selectClass = 'h-8 w-full rounded-lg border border-input bg-transparent px-2 text-xs'

/**
 * The console's "Simulate a caller" control (v1-launch T-6; FR-9, FR-10): pick one of the agent's
 * scenarios with scripted turns and the caller's Kokoro voice, which defaults to one that isn't the
 * agent's (the scenario's own caller voice first).
 */
export function SimulateCallerPicker({
  agentId,
  agentVoice,
  disabled,
  onStart,
}: {
  agentId: string
  agentVoice: string
  disabled?: boolean
  onStart: (choice: SimulateCallerChoice) => void
}) {
  const { data: scenarios, isPending } = useQuery(scenariosQuery(agentId))
  const { data: voiceList } = useQuery(voicesQuery)
  const scripted = (scenarios ?? []).flatMap((s) =>
    s.caller.kind === 'scripted'
      ? [{ id: s.id, name: s.name, turns: s.caller.turns, voice: s.caller_voice_id }]
      : [],
  )
  const [scenarioId, setScenarioId] = useState<string | null>(null)
  const [voiceChoice, setVoiceChoice] = useState<string | null>(null)
  const scenario = scripted.find((s) => s.id === scenarioId) ?? scripted[0]
  const voices = (voiceList?.voices ?? []).filter((v) => v !== agentVoice)
  const voice = voiceChoice ?? callerVoice(voiceList?.voices ?? [], agentVoice, scenario?.voice)

  if (isPending) return null
  if (!scenario)
    return (
      <p className="text-muted-foreground col-span-2 text-xs">
        Add a scenario with scripted turns (Scenarios, top right) to simulate a caller.
      </p>
    )
  return (
    <div className="col-span-2 grid grid-cols-[1fr_1fr_auto] items-end gap-2">
      <div className="flex flex-col gap-1">
        <Label htmlFor="simulate-scenario" className="text-muted-foreground text-xs">
          Scenario
        </Label>
        <select
          id="simulate-scenario"
          className={selectClass}
          value={scenario.id}
          onChange={(e) => {
            setScenarioId(e.target.value)
            setVoiceChoice(null) // the new scenario may bring its own caller voice
          }}
        >
          {scripted.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
      </div>
      <div className="flex flex-col gap-1">
        <Label htmlFor="simulate-voice" className="text-muted-foreground text-xs">
          Caller voice
        </Label>
        <select
          id="simulate-voice"
          className={selectClass}
          value={voice ?? ''}
          disabled={!voices.length}
          onChange={(e) => setVoiceChoice(e.target.value)}
        >
          {voices.map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
        </select>
      </div>
      <Button
        size="sm"
        variant="outline"
        disabled={disabled || !voice}
        title={voice ? 'The studio plays the caller; both voices play here' : 'Needs a second Kokoro voice'}
        onClick={() => voice && onStart({ scenarioName: scenario.name, turns: [...scenario.turns], voice })}
      >
        <Bot className="size-3.5" /> Simulate a caller
      </Button>
    </div>
  )
}
