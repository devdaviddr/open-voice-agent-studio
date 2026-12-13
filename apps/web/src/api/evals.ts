import { queryOptions, useMutation, useQueryClient } from '@tanstack/react-query'
import type {
  EvalRunOut,
  EvalRunStart,
  PassRateOut,
  ScenarioIn,
  ScenarioOut,
  ScenarioSummary,
} from '@/gen/api'
import { api, unwrap } from './client'

export type Scenario = ScenarioOut
export type EvalRun = EvalRunOut
export type PassRate = PassRateOut

/** True while any run is still queued or running, so the list keeps polling (evals FR-8). */
export function hasActiveRun(runs: EvalRun[] | undefined): boolean {
  return !!runs?.some((run) => run.status === 'queued' || run.status === 'running')
}

export const scenariosQuery = (agentId: string) =>
  queryOptions({
    queryKey: ['scenarios', agentId],
    queryFn: () =>
      unwrap(api.GET('/v1/agents/{agent_id}/scenarios', { params: { path: { agent_id: agentId } } })),
  })

export const evalRunsQuery = (agentId: string) =>
  queryOptions({
    queryKey: ['eval-runs', agentId],
    queryFn: () =>
      unwrap(api.GET('/v1/agents/{agent_id}/eval-runs', { params: { path: { agent_id: agentId } } })),
    // Poll while a run is still in flight.
    refetchInterval: (query) => (hasActiveRun(query.state.data) ? 2000 : false),
  })

/** One run with its per-repeat results, for the run detail page (evals FR-5). */
export const evalRunQuery = (agentId: string, runId: string) =>
  queryOptions({
    queryKey: ['eval-run', agentId, runId],
    queryFn: () =>
      unwrap(
        api.GET('/v1/agents/{agent_id}/eval-runs/{run_id}', {
          params: { path: { agent_id: agentId, run_id: runId } },
        }),
      ),
  })

/** Latest pass rate per scenario per version, the draft being `null` (evals FR-8, AC-3). */
export const passRatesQuery = (agentId: string, polling = false) =>
  queryOptions({
    queryKey: ['eval-pass-rates', agentId],
    queryFn: () =>
      unwrap(
        api.GET('/v1/agents/{agent_id}/eval-runs/pass-rates', { params: { path: { agent_id: agentId } } }),
      ),
    refetchInterval: polling ? 3000 : false,
  })

export function useSaveScenario(agentId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, body }: { id?: string; body: ScenarioIn }) =>
      unwrap(
        id
          ? api.PUT('/v1/agents/{agent_id}/scenarios/{scenario_id}', {
              params: { path: { agent_id: agentId, scenario_id: id } },
              body,
            })
          : api.POST('/v1/agents/{agent_id}/scenarios', { params: { path: { agent_id: agentId } }, body }),
      ),
    onSettled: () => qc.invalidateQueries({ queryKey: ['scenarios', agentId] }),
  })
}

/** Turn a finished console session into a scripted scenario (evals FR-3, AC-2). */
export function useSaveSessionAsScenario(agentId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ sessionId, name }: { sessionId: string; name?: string }) =>
      unwrap(
        api.POST('/v1/agents/{agent_id}/scenarios/from-session', {
          params: { path: { agent_id: agentId } },
          body: { session_id: sessionId, name: name ?? null },
        }),
      ),
    onSettled: () => qc.invalidateQueries({ queryKey: ['scenarios', agentId] }),
  })
}

export function useDeleteScenario(agentId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (scenarioId: string) =>
      unwrap(
        api.DELETE('/v1/agents/{agent_id}/scenarios/{scenario_id}', {
          params: { path: { agent_id: agentId, scenario_id: scenarioId } },
        }),
      ),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['scenarios', agentId] })
      qc.invalidateQueries({ queryKey: ['eval-runs', agentId] })
    },
  })
}

export function useStartEvalRun(agentId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: EvalRunStart) =>
      unwrap(api.POST('/v1/agents/{agent_id}/eval-runs', { params: { path: { agent_id: agentId } }, body })),
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ['eval-runs', agentId] })
      qc.invalidateQueries({ queryKey: ['eval-pass-rates', agentId] })
    },
  })
}

/** Stop a run that is still queued or running (evals FR-9). */
export function useCancelEvalRun(agentId: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (runId: string) =>
      unwrap(
        api.POST('/v1/agents/{agent_id}/eval-runs/{run_id}/cancel', {
          params: { path: { agent_id: agentId, run_id: runId } },
        }),
      ),
    onSettled: () => qc.invalidateQueries({ queryKey: ['eval-runs', agentId] }),
  })
}

/** Pass rate as a whole percent, or an en dash when the run has not tallied it yet (evals FR-6). */
export function formatRate(rate: number | null | undefined): string {
  if (rate === null || rate === undefined) return '–'
  return `${Math.round(rate * 100)}%`
}

/** Newest non-null pass rate per scenario, reading `runs` newest-first (evals FR-8). */
export function latestRates(runs: EvalRun[]): Map<string, ScenarioSummary> {
  const latest = new Map<string, ScenarioSummary>()
  for (const run of runs) {
    for (const entry of run.summary) {
      if (entry.pass_rate !== null && !latest.has(entry.scenario_id)) latest.set(entry.scenario_id, entry)
    }
  }
  return latest
}

/** Tally for one version (null = the draft): how many scenarios ran and their combined rate (evals FR-8). */
export function versionRate(
  rates: PassRate[],
  version: number | null,
): { rate: number | null; scenarios: number } {
  const entries = rates.filter((r) => r.version_number === version)
  const passed = entries.reduce((sum, r) => sum + r.passed, 0)
  const failed = entries.reduce((sum, r) => sum + r.failed, 0)
  return { rate: passed + failed ? passed / (passed + failed) : null, scenarios: entries.length }
}

/** Turn the scenario form fields into the API payload (evals FR-2). */
export function buildScenario(input: {
  name: string
  turnsText: string
  outcome: string
  variableName: string
  variableValue: string
  toolName: string
  toolCalled: boolean
  nodeId: string
  nodeVisited: boolean
  callerKind?: 'scripted' | 'persona'
  goal?: string
  description?: string
  maxTurns?: number
  judgedText?: string
}): ScenarioIn {
  const checks: ScenarioIn['checks'] = []
  if (input.outcome.trim()) checks.push({ kind: 'exact', on: 'outcome', equals: input.outcome.trim() })
  if (input.variableName.trim())
    checks.push({
      kind: 'exact',
      on: 'variable',
      name: input.variableName.trim(),
      equals: input.variableValue.trim(),
    })
  // evals FR-4
  if (input.toolName.trim())
    checks.push({ kind: 'exact', on: 'tool', name: input.toolName.trim(), called: input.toolCalled })
  if (input.nodeId.trim())
    checks.push({ kind: 'exact', on: 'node', node_id: input.nodeId.trim(), visited: input.nodeVisited })
  // evals FR-2 judged checks sit after every exact one, one plain-language criterion per line.
  for (const line of (input.judgedText ?? '').split('\n')) {
    const text = line.trim()
    if (text) checks.push({ kind: 'judged', text })
  }
  const maxTurns = input.maxTurns
  return {
    name: input.name,
    mode: 'text',
    caller:
      input.callerKind === 'persona'
        ? {
            kind: 'persona',
            goal: (input.goal ?? '').trim(),
            description: (input.description ?? '').trim(),
            max_turns:
              typeof maxTurns === 'number' && Number.isInteger(maxTurns) && maxTurns >= 1 && maxTurns <= 30
                ? maxTurns
                : 8,
          }
        : {
            kind: 'scripted',
            turns: input.turnsText
              .split('\n')
              .map((turn) => turn.trim())
              .filter(Boolean),
          },
    checks,
    audio_presets: [],
  }
}

/** The judge's verdicts for a repeat, in the order the scenario lists its judged checks (evals FR-5). */
export function judgedVerdicts(
  result: { checks: { [key: string]: unknown }[] },
  scenario: { checks?: unknown[] | null },
): { text: string; passed: boolean | null; reasoning: string }[] {
  const verdicts: { text: string; passed: boolean | null; reasoning: string }[] = []
  for (const entry of result.checks) {
    if (entry.judged !== true) continue
    const index = entry.check_index
    if (typeof index !== 'number') continue
    const check = scenario.checks?.[index]
    if (!check || typeof check !== 'object') continue
    const text = (check as { text?: unknown }).text
    if (typeof text !== 'string') continue
    verdicts.push({
      text,
      passed: typeof entry.passed === 'boolean' ? entry.passed : null,
      reasoning: typeof entry.reasoning === 'string' ? entry.reasoning : '',
    })
  }
  return verdicts
}
