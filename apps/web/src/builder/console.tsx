import { useEffect, useRef, useState, type FormEvent } from 'react'
import { useCall } from './call-store'
import { DemoStage } from './stage-view'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import {
  CircleStop,
  Loader2,
  Mic,
  MicOff,
  Phone,
  Play,
  Presentation,
  RotateCcw,
  Send,
  Square,
  Volume2,
  VolumeX,
  Wrench,
  X,
} from 'lucide-react'
import { toast } from 'sonner'
import { cn } from 'cn'
import { agentQuery } from '@/api/agents'
import { useSaveSessionAsScenario } from '@/api/evals'
import {
  livePollInterval,
  NotRunnableError,
  sessionQuery,
  startSession,
  type SessionTarget,
} from '@/api/sessions'
import { SttError, transcribe as speechToText } from '@/api/stt'
import {
  createSimulatedCall,
  personaLines,
  scriptedLines,
  sessionCallLines,
  simulatedTurnLimit,
  type SimulatedCall,
  type SimulatedCallEnd,
} from '@/api/simulated-caller'
import { synthesize } from '@/api/tts'
import {
  VoiceError,
  createVoiceCall,
  voiceFeed,
  watchSpeaking,
  type VoiceCall,
  type VoiceCallHandlers,
} from '@/api/voice'
import { versionsQuery } from '@/api/versions'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { ScrollArea } from '@/components/ui/scroll-area'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { SimulateCallerPicker, type SimulateCallerChoice } from './simulate-caller'
import { useBuilder } from './store'
import type { ActivityEvent } from './activity'

/** Push-to-talk clips stop on their own after this long (MVP FR-23). */
const MAX_CLIP_MS = 60_000

const track = (e: ActivityEvent) => useBuilder.getState().track(e)

type Voice = { voice_id: string; speed: number }
type Item =
  | { kind: 'agent'; text: string; nodeId?: string; ms?: number; streaming?: boolean }
  | { kind: 'user'; text: string; voice?: boolean }
  | { kind: 'event'; text: string; tone?: 'info' | 'warn' | 'error' }
  | {
      kind: 'tool'
      callId: string
      name: string
      args: Record<string, unknown>
      mock: boolean
      ok?: boolean
      status?: string | number
      latency?: number
      result?: unknown
      error?: string | null
    }

type Status = 'idle' | 'connecting' | 'live' | 'ended'

const label = (id: string) => {
  const n = useBuilder.getState().nodes.find((x) => x.id === id)
  return n && 'label' in n.data ? (n.data as { label: string }).label : (n?.type ?? id)
}

/** The console's line for how a simulated call ended (v1-launch FR-12, FR-15). */
function simulatedEndNote(reason: SimulatedCallEnd): string | null {
  switch (reason) {
    case 'script_done':
      return 'The simulated caller hung up after its last line.'
    case 'turn_limit':
      return 'The simulated caller hung up at the turn limit.'
    case 'stopped':
      return 'Simulated call stopped.'
    default:
      return null // the agent hung up or the call failed: the call status says so
  }
}

function describe(e: Record<string, unknown>): Item | null {
  switch (e.type) {
    case 'node_enter':
      return { kind: 'event', text: `→ ${label(String(e.node_id))}` }
    case 'edge': {
      const c = e.condition as { kind: string; text?: string; expr?: string } | null
      const why = !c ? 'always' : c.kind === 'llm' ? `“${c.text}”` : c.kind === 'cel' ? c.expr : 'else'
      return { kind: 'event', text: `edge fired: ${why}` }
    }
    case 'variable_set':
      return { kind: 'event', text: `set ${e.name} = ${JSON.stringify(e.value)}` }
    case 'variable_rejected':
      return {
        kind: 'event',
        tone: 'warn',
        text: `rejected ${e.name} = ${JSON.stringify(e.value)} (${e.reason})`,
      }
    case 'tool_call':
      return { kind: 'event', text: `tool ${e.name}(${JSON.stringify(e.arguments)})` }
    case 'tool_confirm': {
      const args = Object.entries((e.arguments as Record<string, unknown>) ?? {})
        .map(([k, v]) => `${k}: ${String(v)}`)
        .join(', ')
      return { kind: 'event', tone: 'warn', text: `${e.name} waits for the caller's yes (${args})` }
    }
    case 'knowledge':
      return { kind: 'event', text: `knowledge “${e.query}”: ${(e.results as unknown[]).length} results` }
    case 'memory': {
      const facts = (e.recalled as { fact: string }[]).map((f) => f.fact)
      return {
        kind: 'event',
        text: facts.length ? `remembered: ${facts.join(' · ')}` : 'no memories of this caller yet',
      }
    }
    case 'summary':
      return { kind: 'event', text: `summarised ${e.dropped_messages} older messages` }
    case 'error':
      return { kind: 'event', tone: 'error', text: String(e.message) }
    default:
      return null
  }
}

type ToolItem = Extract<Item, { kind: 'tool' }>

/** One workspace tool call: what was sent, mock or live, and what came back (spec/tools FR-13). */
function ToolRow({ item }: { item: ToolItem }) {
  const args = Object.entries(item.args)
    .map(([k, v]) => `${k}: ${typeof v === 'string' ? v : JSON.stringify(v)}`)
    .join(', ')
  const done = item.status !== undefined
  return (
    <div className="flex flex-col gap-1 rounded-lg border border-amber-500/30 bg-amber-500/5 px-2.5 py-1.5 font-mono text-[11px]">
      <div className="flex flex-wrap items-center gap-1.5">
        <Wrench className="size-3 text-amber-600 dark:text-amber-400" aria-hidden />
        <span className="font-medium">{item.name}</span>
        <span className="text-muted-foreground">({args})</span>
        {item.mock && (
          <Badge variant="outline" className="h-4 px-1 text-[10px]">
            mock
          </Badge>
        )}
        <span className="ml-auto">
          {!done ? (
            <Loader2 className="size-3 animate-spin" aria-label="Calling" />
          ) : (
            <span className={item.ok ? 'text-emerald-600 dark:text-emerald-400' : 'text-destructive'}>
              {String(item.status)} · {item.latency} ms
            </span>
          )}
        </span>
      </div>
      {item.error && <p className="text-destructive">{item.error}</p>}
      {done && item.result !== undefined && item.result !== null && (
        <details>
          <summary className="text-muted-foreground cursor-pointer">result</summary>
          <pre className="mt-1 max-h-48 overflow-auto whitespace-pre-wrap">
            {typeof item.result === 'string' ? item.result : JSON.stringify(item.result, null, 2)}
          </pre>
        </details>
      )}
    </div>
  )
}

export function TestConsole({ agentId, onClose }: { agentId: string; onClose: () => void }) {
  const { data: versions } = useQuery(versionsQuery(agentId))
  const { data: agent } = useQuery(agentQuery(agentId))
  const saveScenario = useSaveSessionAsScenario(agentId)
  const saveState = useBuilder((s) => s.saveState)
  const issues = useBuilder((s) => s.issues.length)
  const [target, setTarget] = useState<string>('draft')
  const [endUser, setEndUser] = useState('')
  const [readAloud, setReadAloud] = useState(false)
  const [status, setStatus] = useState<Status>('idle')
  const [items, setItems] = useState<Item[]>([])
  const [text, setText] = useState('')
  const [sessionId, setSessionId] = useState<string | null>(null)
  const [mic, setMic] = useState<'idle' | 'recording' | 'transcribing'>('idle')
  const [clipMs, setClipMs] = useState(0)
  const recorder = useRef<{
    mr: MediaRecorder
    stream: MediaStream
    timer: number
    cancelled: boolean
  } | null>(null)
  const language = useBuilder((s) => s.meta.settings?.language)
  const ws = useRef<WebSocket | null>(null)
  const audio = useRef<{ queue: Promise<void>; current: HTMLAudioElement | null }>({
    queue: Promise.resolve(),
    current: null,
  })
  const readAloudRef = useRef(readAloud)
  readAloudRef.current = readAloud
  const bottom = useRef<HTMLDivElement>(null)
  // Voice mode (voice/1.0.0 FR-8, T-8): WebRTC call state, kept out of the text path.
  const [mode, setMode] = useState<'text' | 'voice'>('text')
  const [muted, setMuted] = useState(false)
  const [speaking, setSpeaking] = useState({ agent: false, user: false })
  const voice = useRef<VoiceCall | null>(null)
  // Simulated caller (v1-launch T-6, FR-9): the studio plays the caller on an ordinary voice call.
  const sim = useRef<SimulatedCall | null>(null)
  // Its state lives in the shared call store, so the demo stage observes the same call (T-1).
  const stage = useCall((s) => s.stage)
  const stageOpen = useCall((s) => s.stageOpen)
  const callDispatch = useCall((s) => s.dispatch)
  const simulated = stage.caller
    ? {
        voice: stage.caller.voice,
        turn: stage.turn,
        total: stage.caller.total,
        speaking: stage.speaking.caller,
      }
    : null
  const agentVoice = useBuilder((s) => s.meta.settings?.voice?.voice_id ?? 'af_heart')
  const watchers = useRef<{ stop: () => void }[]>([])
  const out = useRef<HTMLAudioElement>(null)
  const lastSeq = useRef(0)

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' })
  }, [items])
  useEffect(() => {
    return () => {
      stop()
      useCall.getState().setStopCall(null)
      useCall.getState().closeStage()
    }
  }, []) // eslint-disable-line react-hooks/exhaustive-deps

  // Live call activity: voice sessions store their turns, tool calls and latency as session events
  // (FR-6), so the call polls the session detail while it is live and appends what is new — the same
  // for a microphone or a simulated call (v1-launch FR-14).
  const voiceLive = mode === 'voice' && status === 'live'
  const { data: voiceDetail, refetch: refetchVoice } = useQuery({
    ...sessionQuery(sessionId ?? ''),
    enabled: voiceLive && Boolean(sessionId),
    refetchInterval: livePollInterval(stageOpen), // 500 ms with the stage open, else 2 s (FR-16)
    retry: false,
  })
  useEffect(() => {
    if (!voiceDetail) return
    const fresh = voiceFeed(voiceDetail.events, lastSeq.current)
    if (!fresh.length) return
    lastSeq.current = Math.max(...fresh.map((i) => i.seq))
    for (const i of fresh) {
      callDispatch({ type: 'feed', item: i })
      if (i.kind === 'event') onEvent(i.event)
      else
        setItems((xs) => [
          ...xs,
          i.kind === 'user'
            ? { kind: 'user', text: i.text, voice: true }
            : i.kind === 'agent'
              ? { kind: 'agent', text: i.text }
              : { kind: 'event', text: i.text },
        ])
    }
  }, [voiceDetail]) // eslint-disable-line react-hooks/exhaustive-deps
  // Once a call ends, read its last events (the closing reply, the end) after the runtime stores them.
  useEffect(() => {
    if (mode !== 'voice' || status !== 'ended' || !sessionId) return
    const t = window.setTimeout(() => void refetchVoice(), 1500)
    return () => window.clearTimeout(t)
  }, [status]) // eslint-disable-line react-hooks/exhaustive-deps

  function speak(text: string, voice: Voice) {
    // Each step catches its own failure: a rejected or stuck promise would silence the queue.
    audio.current.queue = audio.current.queue.then(async () => {
      if (!readAloudRef.current) return
      let url = ''
      try {
        url = URL.createObjectURL(await synthesize(text, voice))
        const el = new Audio(url)
        audio.current.current = el
        const ended = new Promise<void>((done) => {
          el.onended = () => done()
          el.onpause = () => done()
          el.onerror = () => done()
        })
        track({ type: 'local:audio', playing: true })
        // A blocked autoplay rejects play() and never fires `ended`: skip instead of waiting.
        if (
          await el.play().then(
            () => true,
            () => false,
          )
        )
          await ended
      } catch {
        // TTS unreachable: the reply is still shown as text.
      } finally {
        track({ type: 'local:audio', playing: false })
        if (url) URL.revokeObjectURL(url)
      }
    })
  }

  function onEvent(e: Record<string, unknown>) {
    switch (e.type) {
      case 'node_enter':
        track({ type: 'node_enter', node_id: String(e.node_id) })
        break
      case 'edge':
        track({ type: 'edge', edge_id: String(e.edge_id) })
        break
      case 'tool_call':
        track({ type: 'tool_call', name: e.call_id ? String(e.name) : undefined })
        break
      case 'token':
      case 'assistant_message':
      case 'knowledge':
      case 'memory':
      case 'ended':
        track({ type: e.type })
        break
    }
    // Workspace tool calls (they carry a call_id) get their own row (spec/tools FR-13).
    if (e.type === 'tool_call' && e.call_id) {
      const item: Item = {
        kind: 'tool',
        callId: String(e.call_id),
        name: String(e.name),
        args: (e.arguments as Record<string, unknown>) ?? {},
        mock: Boolean(e.mock),
      }
      setItems((xs) => [...xs, item])
      return
    }
    if (e.type === 'tool_result' && e.call_id) {
      setItems((xs) =>
        xs.map((x) =>
          x.kind === 'tool' && x.callId === e.call_id
            ? {
                ...x,
                ok: Boolean(e.ok),
                status: e.status as string | number,
                latency: Number(e.latency_ms ?? 0),
                result: e.result,
                error: (e.error as string | null) ?? null,
                mock: Boolean(e.mock ?? x.mock),
              }
            : x,
        ),
      )
      return
    }
    if (e.type === 'token') {
      setItems((xs) => {
        const last = xs.at(-1)
        if (last?.kind === 'agent' && last.streaming)
          return [...xs.slice(0, -1), { ...last, text: last.text + String(e.text) }]
        return [...xs, { kind: 'agent', text: String(e.text), streaming: true }]
      })
      return
    }
    if (e.type === 'assistant_message') {
      const llm = e.llm as { total_ms: number } | null
      const item: Item = { kind: 'agent', text: String(e.text), nodeId: String(e.node_id), ms: llm?.total_ms }
      setItems((xs) =>
        xs.at(-1)?.kind === 'agent' && (xs.at(-1) as { streaming?: boolean }).streaming
          ? [...xs.slice(0, -1), item]
          : [...xs, item],
      )
      speak(String(e.text), e.voice as Voice)
      return
    }
    if (e.type === 'ended') {
      setItems((xs) => [...xs, { kind: 'event', text: `Session ended (${e.outcome ?? 'ended'})` }])
      setStatus('ended')
      return
    }
    const item = describe(e)
    if (item) setItems((xs) => [...xs, item])
  }

  async function start() {
    stop()
    setItems([])
    setStatus('connecting')
    try {
      const t: SessionTarget = target === 'draft' || target === 'live' ? target : Number(target)
      const s = await startSession({ agent_id: agentId, target: t, end_user_id: endUser.trim() || null })
      setSessionId(s.session_id)
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      const socket = new WebSocket(`${proto}://${location.host}${s.stream_url}`)
      ws.current = socket
      socket.onopen = () => setStatus('live')
      socket.onmessage = (m) => onEvent(JSON.parse(m.data as string))
      socket.onclose = (ev) => {
        setStatus('ended')
        stopRecording(true)
        track({ type: 'local:reset' })
        if (ev.code >= 4000)
          setItems((xs) => [...xs, { kind: 'event', tone: 'error', text: ev.reason || 'Connection refused' }])
      }
    } catch (e) {
      setStatus('idle')
      const message =
        e instanceof NotRunnableError ? `${e.message} (${e.issues.length} problems)` : (e as Error).message
      setItems([{ kind: 'event', tone: 'error', text: message }])
    }
  }

  /** Call-state handlers shared by microphone and simulated calls (FR-8; v1-launch FR-14). */
  function voiceHandlers(intro: string, watchAgent: boolean): VoiceCallHandlers {
    let reachedLive = false
    return {
      onStatus: (s) => {
        if (s !== 'idle') callDispatch({ type: 'status', status: s === 'failed' ? 'ended' : s })
        if (s === 'live') {
          reachedLive = true
          setStatus('live')
          setItems((xs) => [...xs, { kind: 'event', text: intro }])
        } else if (s === 'failed') {
          setStatus('ended')
          if (reachedLive) fail('The voice call dropped. Start a new one to continue.')
        } else if (s === 'ended') setStatus('ended')
      },
      onRemoteStream: (stream) => {
        if (out.current) out.current.srcObject = stream
        if (watchAgent)
          watchers.current.push({
            stop: watchSpeaking(stream, (b) => setSpeaking((x) => ({ ...x, agent: b }))),
          })
      },
      onError: (m) => fail(m, 'warn'),
    }
  }

  function resetForCall() {
    stop()
    setItems([])
    lastSeq.current = 0
    setSessionId(null)
    callDispatch({ type: 'reset' })
    setStatus('connecting')
  }

  function callFailed(e: unknown) {
    voice.current = null
    sim.current = null
    callDispatch({ type: 'reset' })
    useCall.getState().closeStage()
    setStatus('idle')
    const message =
      e instanceof NotRunnableError
        ? `${e.message} (${e.issues.length} problems)`
        : e instanceof VoiceError
          ? e.message
          : (e as Error).message
    setItems((xs) => [...xs, { kind: 'event', tone: 'error', text: message }])
  }

  const runTarget = (): SessionTarget => (target === 'draft' || target === 'live' ? target : Number(target))

  // Voice mode (FR-8): started only from the Start button's click, so the mic
  // permission prompt and audio playback ride a user gesture (NFR-3).
  async function startVoice() {
    resetForCall()
    const call = createVoiceCall(
      { agentId, target: runTarget(), endUserId: endUser.trim() || null },
      voiceHandlers('Voice call live — talk; the agent answers out loud.', true),
    )
    voice.current = call
    try {
      await call.start()
      setSessionId(call.sessionId)
      const local = call.localStream
      if (local)
        watchers.current.push({
          stop: watchSpeaking(local, (b) => setSpeaking((x) => ({ ...x, user: b }))),
        })
    } catch (e) {
      callFailed(e)
    }
  }

  // "Simulate a caller" (v1-launch T-6, T-7; FR-9–FR-15): the same voice call, with the studio
  // speaking a scenario's scripted turns, or its persona's lines, as its microphone. Started from the
  // button's click, like a mic call.
  async function startSimulated(choice: SimulateCallerChoice) {
    resetForCall()
    const { caller } = choice
    const turnLimit = simulatedTurnLimit(caller)
    callDispatch({
      type: 'start',
      caller: {
        name: choice.scenarioName,
        voice: choice.voice,
        kind: caller.kind,
        goal: caller.kind === 'persona' ? caller.goal : (caller.turns[0] ?? ''),
        total: turnLimit,
      },
    })
    // A persona hears the call so far as this session stored it (FR-11).
    const callSoFar = (signal: AbortSignal) => {
      const id = simCall.call.sessionId
      return id ? sessionCallLines(id, signal) : []
    }
    const simCall = createSimulatedCall(
      {
        agentId,
        target: runTarget(),
        endUserId: endUser.trim() || null,
        lines:
          caller.kind === 'scripted'
            ? scriptedLines(caller.turns)
            : personaLines({ agentId, scenarioId: caller.scenarioId, callSoFar }),
        voice: { voice_id: choice.voice, speed: 1 },
        // A script ends after its last line; a persona stops at its own limit (FR-12).
        turnLimit,
      },
      {
        ...voiceHandlers(
          `Simulated call live — the caller (${choice.voice}) plays “${choice.scenarioName}”.`,
          false,
        ),
        onAgentSpeaking: (b) => {
          setSpeaking((x) => ({ ...x, agent: b }))
          callDispatch({ type: 'agentSpeaking', on: b })
        },
        onCallerSpeaking: (b) => callDispatch({ type: 'callerSpeaking', on: b }),
        onCallerLine: (text, turn) => callDispatch({ type: 'callerLine', text, turn }),
        onFinished: (reason) => {
          const note = simulatedEndNote(reason)
          if (note) setItems((xs) => [...xs, { kind: 'event', text: note }])
          callDispatch({ type: 'finished', reason })
          sim.current = null
        },
      },
    )
    sim.current = simCall
    useCall.getState().setStopCall(stopSimulated)
    voice.current = simCall.call
    try {
      await simCall.start()
      setSessionId(simCall.call.sessionId)
    } catch (e) {
      callFailed(e)
    }
  }

  /** Stop for a simulated call, from the console's bar or the demo stage (FR-3). */
  function stopSimulated() {
    stop()
    setStatus('ended')
    callDispatch({ type: 'status', status: 'ended' })
  }

  function stop() {
    if (ws.current && ws.current.readyState === WebSocket.OPEN)
      ws.current.send(JSON.stringify({ type: 'end' }))
    ws.current?.close()
    ws.current = null
    audio.current.current?.pause()
    audio.current.queue = Promise.resolve()
    stopRecording(true)
    // Voice: end the call, close the peer, stop the mic and the level watchers.
    // A simulated caller hangs up first, cutting the line it is speaking (FR-15).
    sim.current?.stop()
    sim.current = null
    for (const w of watchers.current) w.stop()
    watchers.current = []
    voice.current?.end()
    voice.current = null
    if (out.current) out.current.srcObject = null
    setSpeaking({ agent: false, user: false })
    setMuted(false)
    track({ type: 'local:reset' })
  }

  function sendText(t: string, voice = false) {
    if (!t || !ws.current || ws.current.readyState !== WebSocket.OPEN) return false
    audio.current.current?.pause()
    ws.current.send(JSON.stringify({ type: 'user_message', text: t }))
    setItems((xs) => [...xs, { kind: 'user', text: t, voice }])
    track({ type: 'local:user_sent' })
    return true
  }

  function send(e: FormEvent) {
    e.preventDefault()
    if (sendText(text.trim())) setText('')
  }

  const fail = (text: string, tone: 'warn' | 'error' = 'error') =>
    setItems((xs) => [...xs, { kind: 'event', tone, text }])

  // Push-to-talk (MVP FR-23): record a clip, transcribe it with Whisper, send it as the caller.
  async function startRecording() {
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      fail('This browser cannot record audio. Type instead.')
      return
    }
    let stream: MediaStream
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
    } catch {
      fail('Microphone access was blocked. Allow it for this site and try again, or type instead.')
      return
    }
    const mr = new MediaRecorder(stream)
    const chunks: Blob[] = []
    const started = Date.now()
    const timer = window.setInterval(() => {
      const ms = Date.now() - started
      setClipMs(ms)
      if (ms >= MAX_CLIP_MS) stopRecording()
    }, 200)
    const rec = { mr, stream, timer, cancelled: false }
    recorder.current = rec
    mr.ondataavailable = (ev) => ev.data.size && chunks.push(ev.data)
    mr.onstop = () => {
      stream.getTracks().forEach((t) => t.stop())
      track({ type: 'local:listening', on: false })
      if (!rec.cancelled) void transcribe(new Blob(chunks, { type: mr.mimeType || 'audio/webm' }))
      else setMic('idle')
    }
    mr.start()
    setClipMs(0)
    setMic('recording')
    track({ type: 'local:listening', on: true })
  }

  function stopRecording(cancel = false) {
    const rec = recorder.current
    if (!rec) return
    recorder.current = null
    window.clearInterval(rec.timer)
    rec.cancelled = cancel
    if (rec.mr.state !== 'inactive') rec.mr.stop()
    else rec.stream.getTracks().forEach((t) => t.stop())
    if (cancel) setMic('idle')
  }

  async function transcribe(clip: Blob) {
    setMic('transcribing')
    try {
      if (!clip.size) return fail('Nothing was recorded. Try again.', 'warn')
      const heard = (await speechToText(clip, language)).text.trim()
      if (!heard) return fail('Didn’t catch that. Try again, a little closer to the mic.', 'warn')
      if (!sendText(heard, true)) fail('The session ended before the recording was sent.', 'warn')
    } catch (e) {
      fail(e instanceof SttError ? e.message : 'Speech-to-text failed. Type instead.')
    } finally {
      setMic('idle')
    }
  }

  const draftNotReady = target === 'draft' && (saveState !== 'saved' || issues > 0)
  const busy =
    items.at(-1)?.kind === 'user' ||
    (items.at(-1)?.kind === 'agent' && (items.at(-1) as { streaming?: boolean }).streaming)

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center gap-2 border-b px-4 py-3">
        <span className="text-sm font-medium">Test</span>
        <Badge variant={status === 'live' ? 'default' : 'outline'} className="font-normal">
          {status === 'live' && <span className="mr-1 size-1.5 animate-pulse rounded-full bg-emerald-400" />}
          {status}
        </Badge>
        <Button
          variant="ghost"
          size="icon-sm"
          className="ml-auto"
          aria-label={readAloud ? 'Stop reading aloud' : 'Read replies aloud'}
          onClick={() => setReadAloud((r) => !r)}
        >
          {readAloud ? <Volume2 className="size-4" /> : <VolumeX className="size-4" />}
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Close test console"
          onClick={() => {
            stop()
            onClose()
          }}
        >
          <X className="size-4" />
        </Button>
      </div>
      <div className="grid grid-cols-2 gap-2 border-b px-4 py-3">
        <div className="flex flex-col gap-1">
          <Label htmlFor="console-target" className="text-muted-foreground text-xs">
            Run
          </Label>
          <Select value={target} onValueChange={(v) => v && setTarget(v as string)}>
            <SelectTrigger id="console-target" className="h-8 w-full text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="draft">Draft</SelectItem>
              {versions?.map((v) => (
                <SelectItem key={v.number} value={String(v.number)}>
                  v{v.number}
                  {v.is_live ? ' (live)' : ''}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="console-user" className="text-muted-foreground text-xs">
            Test caller ID
          </Label>
          <Input
            id="console-user"
            className="h-8 text-xs"
            placeholder="optional, e.g. ana"
            value={endUser}
            onChange={(e) => setEndUser(e.target.value)}
          />
        </div>
        <div className="col-span-2 flex items-center gap-2">
          {/* Text vs voice mode (FR-8); switching is locked while a session runs. */}
          <div role="group" aria-label="Test mode" className="flex gap-1">
            <Button
              size="xs"
              variant={mode === 'text' ? 'secondary' : 'ghost'}
              aria-pressed={mode === 'text'}
              disabled={status === 'live' || status === 'connecting'}
              onClick={() => setMode('text')}
            >
              Text
            </Button>
            <Button
              size="xs"
              variant={mode === 'voice' ? 'secondary' : 'ghost'}
              aria-pressed={mode === 'voice'}
              disabled={status === 'live' || status === 'connecting'}
              onClick={() => setMode('voice')}
            >
              Voice
            </Button>
          </div>
          {status === 'live' || status === 'connecting' ? (
            <Button
              size="sm"
              variant="outline"
              className="flex-1"
              onClick={() => {
                stop()
                setStatus('ended')
              }}
            >
              <CircleStop className="size-3.5" /> {mode === 'voice' ? 'End call' : 'End session'}
            </Button>
          ) : (
            <Button
              size="sm"
              className="flex-1"
              disabled={draftNotReady}
              onClick={() => void (mode === 'voice' ? startVoice() : start())}
              title={
                draftNotReady
                  ? 'Save and fix the draft first'
                  : mode === 'voice'
                    ? 'Click to call; the browser will ask for microphone access'
                    : undefined
              }
            >
              {status === 'ended' ? (
                <RotateCcw className="size-3.5" />
              ) : mode === 'voice' ? (
                <Phone className="size-3.5" />
              ) : (
                <Play className="size-3.5" />
              )}
              {status === 'ended' ? 'New session' : mode === 'voice' ? 'Start voice call' : 'Start session'}
            </Button>
          )}
        </div>
        {mode === 'voice' && status !== 'live' && status !== 'connecting' && (
          <SimulateCallerPicker
            agentId={agentId}
            agentVoice={agentVoice}
            disabled={draftNotReady}
            onStart={(choice) => void startSimulated(choice)}
          />
        )}
        {draftNotReady && status === 'idle' && (
          <p className="text-muted-foreground col-span-2 text-xs">
            {issues > 0 ? 'Fix the problems in the draft to test it.' : 'Saving the draft…'}
          </p>
        )}
      </div>
      <ScrollArea className="min-h-0 flex-1">
        <div className="flex flex-col gap-2 p-4" aria-live="polite">
          {items.length === 0 && status === 'idle' && (
            <p className="text-muted-foreground text-sm">
              Start a session, then type or press the mic to talk as the caller. The canvas shows what the
              agent is doing.
            </p>
          )}
          {items.map((item, i) =>
            item.kind === 'tool' ? (
              <ToolRow key={i} item={item} />
            ) : item.kind === 'event' ? (
              <p
                key={i}
                className={cn(
                  'font-mono text-[11px]',
                  item.tone === 'error'
                    ? 'text-destructive'
                    : item.tone === 'warn'
                      ? 'text-amber-600 dark:text-amber-400'
                      : 'text-muted-foreground',
                )}
              >
                {item.text}
              </p>
            ) : (
              <div
                key={i}
                className={cn(
                  'max-w-[88%] rounded-2xl px-3 py-2 text-sm',
                  item.kind === 'agent'
                    ? 'bg-muted self-start rounded-bl-sm'
                    : 'bg-primary text-primary-foreground self-end rounded-br-sm',
                )}
              >
                {item.kind === 'user' && item.voice && (
                  <Mic className="mr-1 inline size-3 align-[-1px] opacity-70" aria-label="Spoken" />
                )}
                {item.text}
                {item.kind === 'agent' && item.ms !== undefined && (
                  <div className="text-muted-foreground mt-1 text-[10px] tabular-nums">{item.ms} ms</div>
                )}
              </div>
            ),
          )}
          {busy && status === 'live' && <p className="text-muted-foreground text-xs">Agent is thinking…</p>}
          <div ref={bottom} />
        </div>
      </ScrollArea>
      {mode === 'voice' && (status === 'live' || status === 'connecting') && simulated ? (
        // Simulated call controls (v1-launch FR-14, FR-15): who is speaking, the turn, and Stop.
        <div className="flex items-center gap-3 border-t p-3">
          <Button
            size="sm"
            variant="destructive"
            aria-label="Stop the simulated call"
            onClick={stopSimulated}
          >
            <Square className="size-3.5 fill-current" /> Stop
          </Button>
          <Button size="sm" variant="outline" onClick={() => useCall.getState().openStage()}>
            <Presentation className="size-3.5" /> Demo stage
          </Button>
          <div
            role="status"
            aria-live="polite"
            className="text-muted-foreground flex flex-wrap gap-3 text-xs"
          >
            <span className={speaking.agent ? 'text-foreground font-medium' : undefined}>
              {speaking.agent ? 'Agent is speaking…' : 'Agent quiet'}
            </span>
            <span className={simulated.speaking ? 'text-foreground font-medium' : undefined}>
              {simulated.speaking ? `Caller (${simulated.voice}) is speaking…` : 'Caller listening'}
            </span>
            <span className="tabular-nums">
              Turn {simulated.turn} of {simulated.total}
            </span>
          </div>
        </div>
      ) : mode === 'voice' && (status === 'live' || status === 'connecting') ? (
        // Call controls (FR-8): mute + visible agent/user speaking state.
        <div className="flex items-center gap-3 border-t p-3">
          <Button
            size="icon"
            variant={muted ? 'destructive' : 'outline'}
            aria-pressed={muted}
            aria-label={muted ? 'Unmute microphone' : 'Mute microphone'}
            title={muted ? 'Unmute' : 'Mute'}
            disabled={status !== 'live'}
            onClick={() => {
              const m = !muted
              setMuted(m)
              voice.current?.setMuted(m)
            }}
          >
            {muted ? <MicOff className="size-4" /> : <Mic className="size-4" />}
          </Button>
          <div role="status" aria-live="polite" className="text-muted-foreground flex gap-3 text-xs">
            <span className={speaking.agent ? 'text-foreground font-medium' : undefined}>
              {speaking.agent ? 'Agent is speaking…' : 'Agent quiet'}
            </span>
            <span className={speaking.user ? 'text-foreground font-medium' : undefined}>
              {muted ? 'You are muted' : speaking.user ? 'You are speaking…' : 'Mic open'}
            </span>
          </div>
        </div>
      ) : (
        <form onSubmit={send} className="flex gap-2 border-t p-3">
          <Button
            type="button"
            size="icon"
            variant={mic === 'recording' ? 'destructive' : 'outline'}
            aria-label={mic === 'recording' ? 'Stop and send recording' : 'Talk as the caller'}
            aria-pressed={mic === 'recording'}
            title={mic === 'recording' ? 'Stop and send' : 'Push to talk'}
            disabled={status !== 'live' || mic === 'transcribing'}
            onClick={() => (mic === 'recording' ? stopRecording() : void startRecording())}
          >
            {mic === 'recording' ? (
              <Square className="size-3.5 fill-current" />
            ) : mic === 'transcribing' ? (
              <Loader2 className="size-4 animate-spin" />
            ) : (
              <Mic className="size-4" />
            )}
          </Button>
          {mic === 'idle' ? (
            <Input
              aria-label="Message as the caller"
              placeholder={status === 'live' ? 'Type or press the mic…' : 'Start a session first'}
              disabled={status !== 'live'}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          ) : (
            <div
              className="border-input text-muted-foreground flex h-9 flex-1 items-center gap-2 rounded-md border px-3 text-sm"
              role="status"
            >
              {mic === 'recording' ? (
                <>
                  <span className="size-2 animate-pulse rounded-full bg-rose-500" aria-hidden />
                  Listening… {Math.floor(clipMs / 1000)}s
                  <Button
                    type="button"
                    variant="link"
                    size="xs"
                    className="ml-auto"
                    onClick={() => stopRecording(true)}
                  >
                    Cancel
                  </Button>
                </>
              ) : (
                'Transcribing…'
              )}
            </div>
          )}
          <Button type="submit" size="icon" aria-label="Send" disabled={status !== 'live' || !text.trim()}>
            <Send className="size-4" />
          </Button>
        </form>
      )}
      {/* Agent's live audio leg; attached by onRemoteStream during a voice call. */}
      <audio ref={out} autoPlay playsInline className="hidden" aria-label="Agent voice" />
      <DemoStage agentName={agent?.name ?? 'Agent'} agentVoice={agentVoice} />
      {sessionId && (
        <div className="flex items-center justify-between gap-2 border-t px-4 py-2 text-[11px] text-muted-foreground">
          <p>
            Saved to{' '}
            <Link to="/sessions/$sessionId" params={{ sessionId }} className="underline underline-offset-2">
              Sessions
            </Link>
          </p>
          {status === 'ended' && (
            <Button
              type="button"
              variant="outline"
              size="xs"
              disabled={saveScenario.isPending}
              onClick={() =>
                saveScenario.mutate(
                  { sessionId },
                  {
                    onSuccess: (s) => toast.success(`Saved scenario "${s.name}"`),
                    onError: (e) => toast.error(e.message),
                  },
                )
              }
            >
              Save as scenario
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
