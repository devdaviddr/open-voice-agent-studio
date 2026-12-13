import { describe, expect, it } from 'vitest'
import type { ScenarioSummary } from '@/gen/api'
import {
  buildScenario,
  evalRunQuery,
  formatRate,
  hasActiveRun,
  judgedVerdicts,
  latestRates,
  versionRate,
  type EvalRun,
  type PassRate,
} from './evals'

const run = (id: string, status: string, summary: ScenarioSummary[]): EvalRun => ({
  id,
  agent_id: 'agent-1',
  status,
  repeats: 3,
  scenario_ids: summary.map((s) => s.scenario_id),
  started_at: '2026-11-28T00:00:00Z',
  started_by: 'ana',
  created_at: '2026-11-28T00:00:00Z',
  finished_at: status === 'completed' ? '2026-11-28T00:05:00Z' : null,
  draft_revision: 4,
  version_number: null,
  summary,
})

/** A finished tally: three scenarios repeats, some passed, some failed. */
const tally = (scenario_id: string, passed: number, failed: number, errored = 0): ScenarioSummary => ({
  scenario_id,
  name: 'Support call',
  passed,
  failed,
  errored,
  pass_rate: passed + failed ? passed / (passed + failed) : null,
})

/** A scenario whose repeats all errored, so the run has no rate for it yet. */
const pending = (scenario_id: string): ScenarioSummary => tally(scenario_id, 0, 0, 1)

/** One pass-rate row as the API returns it; `version_number` null means the draft. */
const rate = (
  version_number: number | null,
  scenario_id: string,
  passed: number,
  failed: number,
  errored = 0,
): PassRate => ({
  version_number,
  scenario_id,
  name: 'Support call',
  passed,
  failed,
  errored,
  pass_rate: passed + failed ? passed / (passed + failed) : 0,
  run_id: 'run-1',
  finished_at: '2026-11-28T00:05:00Z',
})

describe('formatRate', () => {
  it('shows a dash when there is no rate yet', () => {
    // evals FR-6
    expect(formatRate(null)).toBe('–')
    expect(formatRate(undefined)).toBe('–')
  })

  it('rounds a fraction to a whole percent', () => {
    // evals FR-6
    expect(formatRate(1)).toBe('100%')
    expect(formatRate(0.6667)).toBe('67%')
    expect(formatRate(0)).toBe('0%')
  })
})

describe('latestRates', () => {
  it('keeps the newest run that has a rate for each scenario', () => {
    // evals FR-8
    const rates = latestRates([
      run('r2', 'completed', [tally('s1', 3, 0)]),
      run('r1', 'completed', [tally('s1', 1, 2)]),
    ])
    expect(rates.get('s1')?.passed).toBe(3)
  })

  it('falls back to an older run when the newest one has no rate yet', () => {
    // evals FR-8
    const rates = latestRates([
      run('r3', 'running', [pending('s1')]),
      run('r2', 'completed', [tally('s1', 2, 1), tally('s2', 1, 1)]),
    ])
    expect(rates.get('s1')?.pass_rate).toBe(2 / 3)
    expect(rates.get('s2')?.pass_rate).toBe(0.5)
  })

  it('is empty when nothing has a rate', () => {
    // evals FR-8
    expect(latestRates([run('r1', 'queued', [pending('s1')])]).size).toBe(0)
  })
})

describe('versionRate', () => {
  it('has nothing to show when no run covered the version', () => {
    // evals FR-8
    expect(versionRate([], 2)).toEqual({ rate: null, scenarios: 0 })
  })

  it('adds up the repeats of every scenario for that version', () => {
    // evals FR-8
    const rates = [rate(2, 's1', 3, 0), rate(2, 's2', 1, 2)]
    expect(versionRate(rates, 2)).toEqual({ rate: 4 / 6, scenarios: 2 })
  })

  it('counts the draft separately from published versions', () => {
    // evals FR-8
    const rates = [rate(2, 's1', 3, 0), rate(1, 's1', 0, 4), rate(null, 's1', 1, 1)]
    expect(versionRate(rates, 2)).toEqual({ rate: 1, scenarios: 1 })
    expect(versionRate(rates, null)).toEqual({ rate: 0.5, scenarios: 1 })
    expect(versionRate(rates, 3)).toEqual({ rate: null, scenarios: 0 })
  })

  it('has no rate when the repeats were all errored', () => {
    // evals FR-8
    expect(versionRate([rate(2, 's1', 0, 0, 3)], 2)).toEqual({ rate: null, scenarios: 1 })
  })
})

describe('hasActiveRun', () => {
  it('is true while a run is queued or running', () => {
    // evals FR-8
    expect(hasActiveRun([run('r1', 'queued', [])])).toBe(true)
    expect(hasActiveRun([run('r1', 'completed', []), run('r2', 'running', [])])).toBe(true)
  })

  it('is false once every run is finished', () => {
    // evals FR-8
    expect(hasActiveRun([run('r1', 'completed', []), run('r2', 'failed', [])])).toBe(false)
    expect(hasActiveRun([])).toBe(false)
    expect(hasActiveRun(undefined)).toBe(false)
  })
})

describe('buildScenario', () => {
  it('turns the form into a scripted text scenario with both checks', () => {
    // evals FR-2
    const scenario = buildScenario({
      name: 'Refund call',
      turnsText: 'Hi, I want a refund.\nMy order is 42.',
      outcome: 'refund_issued',
      variableName: 'order_id',
      variableValue: '42',
      toolName: '',
      toolCalled: false,
      nodeId: '',
      nodeVisited: false,
    })
    expect(scenario).toEqual({
      name: 'Refund call',
      mode: 'text',
      caller: { kind: 'scripted', turns: ['Hi, I want a refund.', 'My order is 42.'] },
      checks: [
        { kind: 'exact', on: 'outcome', equals: 'refund_issued' },
        { kind: 'exact', on: 'variable', name: 'order_id', equals: '42' },
      ],
      audio_presets: [],
    })
  })

  it('drops blank lines, surrounding spaces and empty checks', () => {
    // evals FR-2, evals FR-4
    const scenario = buildScenario({
      name: 'Greeting',
      turnsText: '  hello  \n\n   \n  world ',
      outcome: '   ',
      variableName: '',
      variableValue: 'ignored',
      toolName: '   ',
      toolCalled: false,
      nodeId: '',
      nodeVisited: false,
    })
    expect(scenario.caller).toEqual({ kind: 'scripted', turns: ['hello', 'world'] })
    expect(scenario.checks).toEqual([])
  })

  it('adds a tool check that the tool was called', () => {
    // evals FR-4
    const scenario = buildScenario({
      name: 'Refund call',
      turnsText: 'I want a refund.',
      outcome: '',
      variableName: '',
      variableValue: '',
      toolName: 'issue_refund',
      toolCalled: true,
      nodeId: '',
      nodeVisited: false,
    })
    expect(scenario.checks).toEqual([{ kind: 'exact', on: 'tool', name: 'issue_refund', called: true }])
  })

  it('adds a tool check asserting the tool was not called', () => {
    // evals FR-4
    const scenario = buildScenario({
      name: 'Greeting',
      turnsText: 'hello',
      outcome: '',
      variableName: '',
      variableValue: '',
      toolName: '  issue_refund  ',
      toolCalled: false,
      nodeId: '',
      nodeVisited: false,
    })
    expect(scenario.checks).toEqual([{ kind: 'exact', on: 'tool', name: 'issue_refund', called: false }])
  })

  it('adds a node check that the node was visited', () => {
    // evals FR-4
    const scenario = buildScenario({
      name: 'Refund call',
      turnsText: 'I want a refund.',
      outcome: '',
      variableName: '',
      variableValue: '',
      toolName: '',
      toolCalled: false,
      nodeId: 'refund-desk',
      nodeVisited: true,
    })
    expect(scenario.checks).toEqual([{ kind: 'exact', on: 'node', node_id: 'refund-desk', visited: true }])
  })

  it('adds a node check asserting the node was not visited', () => {
    // evals FR-4
    const scenario = buildScenario({
      name: 'Greeting',
      turnsText: 'hello',
      outcome: '',
      variableName: '',
      variableValue: '',
      toolName: '',
      toolCalled: false,
      nodeId: 'escalation',
      nodeVisited: false,
    })
    expect(scenario.checks).toEqual([{ kind: 'exact', on: 'node', node_id: 'escalation', visited: false }])
  })

  it('orders the checks outcome, variable, tool then node', () => {
    // evals FR-4
    const scenario = buildScenario({
      name: 'Refund call',
      turnsText: 'I want a refund.',
      outcome: 'refund_issued',
      variableName: 'order_id',
      variableValue: '42',
      toolName: 'issue_refund',
      toolCalled: true,
      nodeId: 'refund-desk',
      nodeVisited: true,
    })
    expect((scenario.checks ?? []).map((check) => ('on' in check ? check.on : 'judged'))).toEqual([
      'outcome',
      'variable',
      'tool',
      'node',
    ])
  })

  it('defaults to the scripted caller when no caller kind is given', () => {
    // evals FR-2
    const scenario = buildScenario({
      name: 'Greeting',
      turnsText: 'hello\nworld',
      outcome: '',
      variableName: '',
      variableValue: '',
      toolName: '',
      toolCalled: false,
      nodeId: '',
      nodeVisited: false,
    })
    expect(scenario.caller).toEqual({ kind: 'scripted', turns: ['hello', 'world'] })
  })

  it('builds a persona caller that improvises toward the goal', () => {
    // evals FR-2
    const scenario = buildScenario({
      name: 'Refund call',
      turnsText: 'ignored turns',
      outcome: 'refund_issued',
      variableName: '',
      variableValue: '',
      toolName: '',
      toolCalled: false,
      nodeId: '',
      nodeVisited: false,
      callerKind: 'persona',
      goal: '  get a refund for order 42  ',
    })
    expect(scenario.caller).toEqual({
      kind: 'persona',
      goal: 'get a refund for order 42',
      description: '',
      max_turns: 8,
    })
  })

  it('uses the given persona description and max turns', () => {
    // evals FR-2
    const scenario = buildScenario({
      name: 'Refund call',
      turnsText: '',
      outcome: '',
      variableName: '',
      variableValue: '',
      toolName: '',
      toolCalled: false,
      nodeId: '',
      nodeVisited: false,
      callerKind: 'persona',
      goal: 'upsell the plan',
      description: '  a hesitant caller  ',
      maxTurns: 12,
    })
    expect(scenario.caller).toEqual({
      kind: 'persona',
      goal: 'upsell the plan',
      description: 'a hesitant caller',
      max_turns: 12,
    })
  })

  it('falls back to eight turns when max turns is out of range or not a whole number', () => {
    // evals FR-2
    const base = {
      name: 'Refund call',
      turnsText: '',
      outcome: '',
      variableName: '',
      variableValue: '',
      toolName: '',
      toolCalled: false,
      nodeId: '',
      nodeVisited: false,
      callerKind: 'persona' as const,
      goal: 'get a refund',
    }
    for (const maxTurns of [0, 31, 2.5, undefined]) {
      expect(buildScenario({ ...base, maxTurns }).caller).toEqual({
        kind: 'persona',
        goal: 'get a refund',
        description: '',
        max_turns: 8,
      })
    }
    expect(buildScenario({ ...base, maxTurns: 1 }).caller).toMatchObject({ max_turns: 1 })
    expect(buildScenario({ ...base, maxTurns: 30 }).caller).toMatchObject({ max_turns: 30 })
  })

  it('appends judged checks after the exact ones and drops blank lines', () => {
    // evals FR-2
    const scenario = buildScenario({
      name: 'Refund call',
      turnsText: 'I want a refund.',
      outcome: 'refund_issued',
      variableName: '',
      variableValue: '',
      toolName: 'issue_refund',
      toolCalled: true,
      nodeId: '',
      nodeVisited: false,
      judgedText: '  stayed on topic  \n\n   \nasked for the order number',
    })
    expect(scenario.checks).toEqual([
      { kind: 'exact', on: 'outcome', equals: 'refund_issued' },
      { kind: 'exact', on: 'tool', name: 'issue_refund', called: true },
      { kind: 'judged', text: 'stayed on topic' },
      { kind: 'judged', text: 'asked for the order number' },
    ])
  })

  it('has no judged checks when the judged text is absent or blank', () => {
    // evals FR-2
    const scenario = buildScenario({
      name: 'Greeting',
      turnsText: 'hello',
      outcome: '',
      variableName: '',
      variableValue: '',
      toolName: '',
      toolCalled: false,
      nodeId: '',
      nodeVisited: false,
      judgedText: '   \n  ',
    })
    expect(scenario.checks).toEqual([])
  })
})

describe('judgedVerdicts', () => {
  it('lists only the judged checks, in scenario order', () => {
    // evals FR-5
    const scenario = {
      checks: [
        { kind: 'exact', on: 'outcome', equals: 'refund_issued' },
        { kind: 'judged', text: 'stayed on topic' },
        { kind: 'judged', text: 'offered a refund' },
      ],
    }
    const result = {
      checks: [
        { check_index: 0, passed: true, reasoning: null, judged: false },
        { check_index: 1, passed: true, reasoning: 'the caller never strayed', judged: true },
        { check_index: 2, passed: false, reasoning: 'it hung up first', judged: true },
      ],
    }
    expect(judgedVerdicts(result, scenario)).toEqual([
      { text: 'stayed on topic', passed: true, reasoning: 'the caller never strayed' },
      { text: 'offered a refund', passed: false, reasoning: 'it hung up first' },
    ])
  })

  it('maps a null verdict to null and a missing reasoning to an empty string', () => {
    // evals FR-5
    const scenario = { checks: [{ kind: 'judged', text: 'was polite' }] }
    expect(
      judgedVerdicts({ checks: [{ check_index: 0, passed: null, reasoning: null, judged: true }] }, scenario),
    ).toEqual([{ text: 'was polite', passed: null, reasoning: '' }])
  })

  it('skips judged entries whose scenario check has no text', () => {
    // evals FR-5
    expect(
      judgedVerdicts(
        { checks: [{ check_index: 0, passed: true, reasoning: 'ok', judged: true }] },
        { checks: [{ kind: 'exact', on: 'outcome', equals: 'refund_issued' }] },
      ),
    ).toEqual([])
    expect(
      judgedVerdicts({ checks: [{ check_index: 5, passed: true, judged: true }] }, { checks: null }),
    ).toEqual([])
  })
})

describe('evalRunQuery', () => {
  it('is keyed by agent and run so the detail page can refetch it', () => {
    // evals FR-5
    expect(evalRunQuery('agent-1', 'run-1').queryKey).toEqual(['eval-run', 'agent-1', 'run-1'])
  })
})
