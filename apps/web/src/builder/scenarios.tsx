import { useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { FlaskConical, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import {
  buildScenario,
  evalRunQuery,
  evalRunsQuery,
  formatRate,
  hasActiveRun,
  judgedVerdicts,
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
  // The newest run that has finished, the one whose judge verdicts we can read (evals FR-5).
  const finishedRun = runs.find((run) => run.status === 'done' || run.status === 'cancelled')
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

            {finishedRun && <RunResults agentId={agentId} runId={finishedRun.id} scenarios={scenarios} />}

            <ScenarioForm agentId={agentId} />
          </div>
        </ScrollArea>
      </SheetContent>
    </Sheet>
  )
}

/** How a repeat's judged check reads in plain words (evals FR-5). */
function verdictLabel(passed: boolean | null): string {
  if (passed === null) return 'Unclear'
  return passed ? 'Met' : 'Not met'
}

/** The judge's verdicts for the finished repeats of a run; silent when nothing was judged (evals FR-5). */
export function RunResults({
  agentId,
  runId,
  scenarios,
}: {
  agentId: string
  runId: string
  scenarios: Scenario[]
}) {
  const { data: run } = useQuery(evalRunQuery(agentId, runId))
  if (!run) return null

  const rows: { name: string; repeat: number; verdicts: ReturnType<typeof judgedVerdicts> }[] = []
  for (const result of run.results) {
    const scenario = scenarios.find((s) => s.id === result.scenario_id)
    if (!scenario) continue
    const verdicts = judgedVerdicts(result, scenario)
    if (verdicts.length > 0) rows.push({ name: scenario.name, repeat: result.repeat, verdicts })
  }
  if (rows.length === 0) return null

  return (
    <div className="flex flex-col gap-1.5">
      <h3 className="text-sm font-medium">Judged checks in the latest run</h3>
      {rows.map((row) => (
        <div key={`${row.name}-${row.repeat}`} className="flex flex-col gap-1">
          <p className="text-muted-foreground text-xs">
            {row.name} · repeat {row.repeat}
          </p>
          <ul className="flex flex-col gap-1.5">
            {row.verdicts.map((verdict, index) => (
              <li key={index} className="bg-muted rounded-md px-2.5 py-2">
                <span className="block text-sm">{verdict.text}</span>
                <span className="block text-[11px] font-medium">{verdictLabel(verdict.passed)}</span>
                {verdict.reasoning && (
                  <span className="text-muted-foreground block text-[11px]">{verdict.reasoning}</span>
                )}
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  )
}

export function ScenarioForm({ agentId }: { agentId: string }) {
  const save = useSaveScenario(agentId)
  const [name, setName] = useState('')
  // A persona caller is invented by the LLM from a goal, so there are no lines to type (evals FR-2).
  const [callerKind, setCallerKind] = useState<'scripted' | 'persona'>('scripted')
  const [turnsText, setTurnsText] = useState('')
  const [goal, setGoal] = useState('')
  const [description, setDescription] = useState('')
  const [maxTurns, setMaxTurns] = useState('8')
  const [judgedText, setJudgedText] = useState('')
  const [outcome, setOutcome] = useState('')
  const [variableName, setVariableName] = useState('')
  const [variableValue, setVariableValue] = useState('')
  const [toolName, setToolName] = useState('')
  const [nodeId, setNodeId] = useState('')
  const canAdd =
    Boolean(name.trim()) &&
    (callerKind === 'scripted' ? turnsText.split('\n').some((turn) => turn.trim()) : Boolean(goal.trim()))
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
          callerKind,
          goal,
          description,
          maxTurns: Number(maxTurns),
          judgedText,
        }),
      },
      {
        onSuccess: () => {
          setName('')
          setCallerKind('scripted')
          setTurnsText('')
          setGoal('')
          setDescription('')
          setMaxTurns('8')
          setJudgedText('')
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
        <Label htmlFor="scenario-caller">Caller</Label>
        <select
          id="scenario-caller"
          value={callerKind}
          onChange={(event) => setCallerKind(event.target.value as 'scripted' | 'persona')}
          className="rounded-lg border border-input bg-transparent px-2.5 py-2 text-sm"
        >
          <option value="scripted">Scripted lines</option>
          <option value="persona">Persona played by the LLM</option>
        </select>
      </div>
      {callerKind === 'scripted' ? (
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="scenario-turns">What the caller says, one line per turn</Label>
          <Textarea
            id="scenario-turns"
            value={turnsText}
            placeholder={'I booked a table for two on Friday\nIt was the wrong date, I want a refund'}
            onChange={(event) => setTurnsText(event.target.value)}
          />
        </div>
      ) : (
        <>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="scenario-goal">Goal</Label>
            <Input
              id="scenario-goal"
              value={goal}
              placeholder="Get a refund for the wrong booking"
              onChange={(event) => setGoal(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="scenario-description">About the caller (optional)</Label>
            <Textarea
              id="scenario-description"
              value={description}
              placeholder="A busy parent who is late for the appointment"
              onChange={(event) => setDescription(event.target.value)}
            />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="scenario-max-turns">Max turns</Label>
            <Input
              id="scenario-max-turns"
              type="number"
              min={1}
              max={30}
              value={maxTurns}
              onChange={(event) => setMaxTurns(event.target.value)}
            />
          </div>
        </>
      )}
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="scenario-judged">Judged criteria (optional, one per line)</Label>
        <Textarea
          id="scenario-judged"
          value={judgedText}
          placeholder={'The agent apologised\nThe agent offered a replacement date'}
          onChange={(event) => setJudgedText(event.target.value)}
        />
        <p className="text-muted-foreground text-[11px]">
          A judge scores these and explains why. They never decide pass or fail.
        </p>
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
