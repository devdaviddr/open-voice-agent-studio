import { useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { FlaskConical, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import {
  buildScenario,
  evalRunsQuery,
  formatRate,
  hasActiveRun,
  latestRates,
  scenariosQuery,
  type Scenario,
  useCancelEvalRun,
  useDeleteScenario,
  useSaveScenario,
  useStartEvalRun,
} from '@/api/evals'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { ScrollArea } from '@/components/ui/scroll-area'
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from '@/components/ui/sheet'
import { Textarea } from '@/components/ui/textarea'

/** "4 lines" for a scripted caller, "persona" when the caller is generated (evals FR-2). */
function callerLabel(scenario: Scenario): string {
  return scenario.caller.kind === 'scripted' ? `${scenario.caller.turns.length} lines` : 'persona'
}

/** Header button + sheet: write scenarios, run them on the draft, read the pass rates (evals FR-6). */
export function ScenariosButton({ agentId }: { agentId: string }) {
  const { data: scenarios = [] } = useQuery(scenariosQuery(agentId))
  const { data: runs = [] } = useQuery(evalRunsQuery(agentId))
  const rates = latestRates(runs)
  const running = hasActiveRun(runs)
  // The run still in flight, newest first (evals FR-9).
  const activeRun = runs.find((run) => run.status === 'queued' || run.status === 'running')
  const startRun = useStartEvalRun(agentId)
  const cancelRun = useCancelEvalRun(agentId)
  const del = useDeleteScenario(agentId)
  const fail = (err: Error) => toast.error(err.message)

  return (
    <Sheet>
      <SheetTrigger render={<Button variant="outline" size="sm" />}>
        <FlaskConical className="size-3.5" /> Scenarios ({scenarios.length})
      </SheetTrigger>
      <SheetContent side="right" className="w-[26rem] gap-0">
        <SheetHeader className="border-b">
          <SheetTitle>Scenarios</SheetTitle>
          <SheetDescription>
            Replay scripted conversations against the draft and see how often the agent does the right thing.
          </SheetDescription>
        </SheetHeader>
        <ScrollArea className="min-h-0 flex-1 px-4 pb-4">
          <div className="flex flex-col gap-4">
            <div className="flex flex-col gap-1.5">
              <Button
                size="sm"
                disabled={scenarios.length === 0 || running}
                onClick={() =>
                  startRun.mutate(
                    { scenario_ids: scenarios.map((s) => s.id), target: 'draft' },
                    { onError: fail },
                  )
                }
              >
                <FlaskConical className="size-3.5" /> Run all on the draft
              </Button>
              {running && (
                <div className="flex items-center gap-2">
                  <p className="text-muted-foreground text-xs" role="status">
                    Running… results update here.
                  </p>
                  <Button
                    variant="outline"
                    size="xs"
                    disabled={!activeRun || cancelRun.isPending}
                    onClick={() => {
                      if (!activeRun) return
                      cancelRun.mutate(activeRun.id, {
                        onSuccess: () => toast.success('Run cancelled'),
                        onError: fail,
                      })
                    }}
                  >
                    Cancel run
                  </Button>
                </div>
              )}
            </div>

            {scenarios.length === 0 && (
              <p className="text-muted-foreground text-sm">No scenarios yet. Add one below.</p>
            )}
            <ul className="flex flex-col gap-1.5">
              {scenarios.map((s) => {
                const summary = rates.get(s.id)
                return (
                  <li key={s.id} className="bg-muted flex items-center gap-2 rounded-md px-2.5 py-2">
                    <div className="min-w-0 flex-1">
                      <span className="block text-sm font-medium">{s.name}</span>
                      <span className="text-muted-foreground block text-[11px]">
                        {callerLabel(s)} · {formatRate(summary?.pass_rate)}
                        {summary && (
                          <span>
                            {' '}
                            {summary.passed} passed · {summary.failed} failed
                            {summary.errored > 0 && ` · ${summary.errored} errored`}
                          </span>
                        )}
                      </span>
                    </div>
                    <Button
                      variant="ghost"
                      size="icon-xs"
                      aria-label={`Delete scenario: ${s.name}`}
                      onClick={() => del.mutate(s.id, { onError: fail })}
                    >
                      <Trash2 className="size-3" />
                    </Button>
                  </li>
                )
              })}
            </ul>

            <ScenarioForm agentId={agentId} />
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}

function ScenarioForm({ agentId }: { agentId: string }) {
  const save = useSaveScenario(agentId)
  const [name, setName] = useState('')
  const [turnsText, setTurnsText] = useState('')
  const [outcome, setOutcome] = useState('')
  const [variableName, setVariableName] = useState('')
  const [variableValue, setVariableValue] = useState('')
  const [toolName, setToolName] = useState('')
  const [nodeId, setNodeId] = useState('')
  const canAdd = Boolean(name.trim()) && turnsText.split('\n').some((turn) => turn.trim())
  const fail = (err: Error) => toast.error(err.message)

  function submit(e: FormEvent) {
    e.preventDefault()
    save.mutate(
      {
        body: buildScenario({
          name,
          turnsText,
          outcome,
          variableName,
          variableValue,
          // A name filled in here always means "must happen" (evals FR-4).
          toolName,
          toolCalled: true,
          nodeId,
          nodeVisited: true,
        }),
      },
      {
        onSuccess: () => {
          setName('')
          setTurnsText('')
          setOutcome('')
          setVariableName('')
          setVariableValue('')
          setToolName('')
          setNodeId('')
        },
        onError: fail,
      },
    )
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <h3 className="text-sm font-medium">New scenario</h3>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="scenario-name">Name</Label>
        <Input
          id="scenario-name"
          value={name}
          maxLength={120}
          placeholder="Refund caller who booked the wrong date"
          onChange={(event) => setName(event.target.value)}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="scenario-turns">What the caller says, one line per turn</Label>
        <Textarea
          id="scenario-turns"
          value={turnsText}
          placeholder={'I booked a table for two on Friday\nIt was the wrong date, I want a refund'}
          onChange={(event) => setTurnsText(event.target.value)}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="scenario-outcome">Expected outcome (optional)</Label>
        <Input
          id="scenario-outcome"
          value={outcome}
          placeholder="refund_issued"
          onChange={(event) => setOutcome(event.target.value)}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="scenario-variable">Variable that must be set (optional)</Label>
        <div className="flex gap-2">
          <Input
            id="scenario-variable"
            value={variableName}
            placeholder="refund_amount"
            onChange={(event) => setVariableName(event.target.value)}
          />
          <Input
            id="scenario-variable-value"
            aria-label="Variable value"
            value={variableValue}
            placeholder="25"
            onChange={(event) => setVariableValue(event.target.value)}
          />
        </div>
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="scenario-tool">Tool that must be called (optional)</Label>
        <Input
          id="scenario-tool"
          value={toolName}
          placeholder="issue_refund"
          onChange={(event) => setToolName(event.target.value)}
        />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="scenario-node">Node that must be visited (optional)</Label>
        <Input
          id="scenario-node"
          value={nodeId}
          placeholder="refund-desk"
          onChange={(event) => setNodeId(event.target.value)}
        />
      </div>
      <Button type="submit" size="sm" disabled={save.isPending || !canAdd}>
        Add scenario
      </Button>
    </form>
  )
}
