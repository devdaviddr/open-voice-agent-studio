import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Bot } from 'lucide-react'
import { scenariosQuery } from '@/api/evals'
import { callerVoice } from '@/api/simulated-caller'
import { voicesQuery } from '@/api/tts'
import { Button } from '@/components/ui/button'
import { Label } from '@/components/ui/label'

/**
 * What "Simulate a caller" plays, in one caller voice (FR-9, FR-10): a scenario's scripted turns, or
 * its persona improvising up to its turn limit (v1-launch T-7, FR-11).
 */
export type SimulateCallerChoice = {
  scenarioName: string
  caller: { kind: 'scripted'; turns: string[] } | { kind: 'persona'; scenarioId: string; maxTurns: number }
  voice: string
}

/** How many caller lines the call allows: the script's length, or the persona's own limit (FR-12). */
export function simulatedTurnLimit(caller: SimulateCallerChoice['caller']): number {
  return caller.kind === 'scripted' ? caller.turns.length : caller.maxTurns
}

const selectClass = 'h-8 w-full rounded-lg border border-input bg-transparent px-2 text-xs'

/**
 * The console's "Simulate a caller" control (v1-launch T-6, T-7; FR-9–FR-11): pick one of the agent's
 * scenarios, scripted or persona, and the caller's Kokoro voice, which defaults to one that isn't the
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
  const playable = (scenarios ?? []).map((s) => {
    const caller: SimulateCallerChoice['caller'] =
      s.caller.kind === 'scripted'
        ? { kind: 'scripted', turns: [...s.caller.turns] }
        : { kind: 'persona', scenarioId: s.id, maxTurns: s.caller.max_turns }
    const label = caller.kind === 'persona' ? `${s.name} (persona)` : s.name
    return { id: s.id, name: s.name, label, voice: s.caller_voice_id, caller }
  })
  const [scenarioId, setScenarioId] = useState<string | null>(null)
  const [voiceChoice, setVoiceChoice] = useState<string | null>(null)
  const scenario = playable.find((s) => s.id === scenarioId) ?? playable[0]
  const voices = (voiceList?.voices ?? []).filter((v) => v !== agentVoice)
  const voice = voiceChoice ?? callerVoice(voiceList?.voices ?? [], agentVoice, scenario?.voice)

  if (isPending) return null
  if (!scenario)
    return (
      <p className="text-muted-foreground col-span-2 text-xs">
        Add a scenario with scripted turns or a persona (Scenarios, top right) to simulate a caller.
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
          {playable.map((s) => (
            <option key={s.id} value={s.id}>
              {s.label}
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
        onClick={() => voice && onStart({ scenarioName: scenario.name, caller: scenario.caller, voice })}
      >
        <Bot className="size-3.5" /> Simulate a caller
      </Button>
    </div>
  )
}
