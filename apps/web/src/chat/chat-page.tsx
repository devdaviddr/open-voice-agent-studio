import { memo, useEffect, useMemo, useReducer, useRef, useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from '@tanstack/react-router'
import { ArrowLeft, Loader2, Mic, Phone, PhoneOff, RotateCcw, Send, Volume2, VolumeX } from 'lucide-react'
import { cn } from 'cn'
import { agentQuery } from '@/api/agents'
import { createReadAloud, type ReadAloud, type Voice } from '@/api/read-aloud'
import { NotRunnableError } from '@/api/sessions'
import { openTextSession, type TextSession } from '@/api/text-session'
import { versionQuery } from '@/api/versions'
import { usePushToTalk } from '@/builder/use-push-to-talk'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { watchLevel } from './audio-level'
import { initialChat, nextChat, ORB_LABEL, stepLabels, type ChatLine } from './chat'
import { Orb } from './orb'
import { Panel } from './panel'
import { useChatCall } from './use-chat-call'

/** The chat view (live-chat FR-1–FR-5, FR-7, FR-10): talk to an agent's live version. */
export function ChatPage({ agentId }: { agentId: string }) {
  const { data: agent } = useQuery(agentQuery(agentId))
  const live = agent?.live_version ?? null
  if (!agent) return null
  if (!live)
    return (
      <div className="flex h-screen flex-col items-center justify-center gap-3 p-6 text-center">
        <h1 className="text-lg font-semibold">{agent.name} isn’t published yet</h1>
        <p className="text-muted-foreground max-w-sm text-sm">
          The chat view talks to the live version. Publish the agent from the builder first.
        </p>
        <Button nativeButton={false} render={<Link to="/agents/$agentId" params={{ agentId }} />}>
          Back to the builder
        </Button>
      </div>
    )
  return <LiveChat agentId={agentId} name={agent.name} version={live} />
}

function LiveChat({ agentId, name, version }: { agentId: string; name: string; version: number }) {
  const { data: v } = useQuery(versionQuery(agentId, version))
  const labels = useMemo(() => stepLabels(v?.spec), [v])
  const [state, dispatch] = useReducer(nextChat, undefined, () => initialChat(true))
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [open, setOpen] = useState(false) // the session's stream is connected
  const [round, setRound] = useState(0) // bumped by New chat
  const wide = useWide()
  const session = useRef<TextSession | null>(null)
  const reader = useRef<ReadAloud | null>(null)
  const speakRef = useRef(state.speakReplies)
  useEffect(() => {
    speakRef.current = state.speakReplies
    if (!state.speakReplies) reader.current?.stop()
  }, [state.speakReplies])

  // One text session against live per round; replies are read aloud in the agent's voice (FR-3–FR-5).
  useEffect(() => {
    let stopLevel: (() => void) | null = null
    const r = createReadAloud({
      enabled: () => speakRef.current,
      onPlaying: (playing, el) => {
        dispatch({ type: 'audio', playing })
        // The orb follows the reply's measured level while it plays (live-chat FR-9).
        stopLevel?.()
        stopLevel = playing && el ? watchLevel(el, (value) => dispatch({ type: 'level', value })) : null
      },
    })
    reader.current = r
    let closed = false
    let opened: TextSession | null = null
    openTextSession(
      { agentId, target: 'live' },
      {
        onOpen: () => setOpen(true),
        onEvent: (event) => {
          dispatch({ type: 'event', event })
          if (event.type === 'assistant_message' && typeof event.text === 'string')
            r.speak(event.text, (event.voice as Voice | undefined) ?? { voice_id: 'af_heart', speed: 1 })
        },
        onClose: (code, reason) => {
          setOpen(false)
          if (code >= 4000) setError(reason || 'The session was refused.')
        },
      },
    )
      .then((s) => {
        if (closed) return s.end()
        opened = s
        session.current = s
      })
      .catch((e: unknown) =>
        setError(e instanceof NotRunnableError ? `${e.message} (${e.issues.length} problems)` : String(e)),
      )
    return () => {
      closed = true
      opened?.end()
      session.current = null
      r.stop()
      stopLevel?.()
    }
  }, [agentId, round])

  // Push-to-talk (FR-4): the clip is transcribed and sent as a turn in the same session; the orb
  // listens, and grows with the microphone's level, while it records.
  const micLevel = useRef<(() => void) | null>(null)
  const mic = usePushToTalk({
    language: v?.spec.settings.language,
    onText: (t) => void say(t),
    onError: (m) => {
      setError(m)
      dispatch({ type: 'audio', playing: false }) // back to ready
    },
    onListening: (on, stream) => {
      dispatch({ type: 'mic', on })
      micLevel.current?.()
      micLevel.current =
        on && stream ? watchLevel(stream, (value) => dispatch({ type: 'level', value })) : null
    },
  })
  useEffect(() => () => micLevel.current?.(), [])

  // Call (FR-6): a real-time voice session against live; typing waits until it ends.
  const call = useChatCall({ agentId, dispatch, onError: setError })

  /** Send a turn: typed, spoken, or a choice clicked in the panel (live-chat FR-4, FR-14). */
  function say(t: string) {
    reader.current?.current()?.pause()
    if (!session.current?.send(t)) return false
    dispatch({ type: 'sent' })
    return true
  }

  function send(e: FormEvent) {
    e.preventDefault()
    if (say(text)) setText('')
  }

  function newChat() {
    call.end()
    mic.stop(true)
    dispatch({ type: 'reset' })
    setError(null)
    setOpen(false)
    setRound((n) => n + 1)
  }

  return (
    <div className="bg-background flex h-screen flex-col overflow-y-auto xl:grid xl:grid-cols-[320px_minmax(0,1fr)_380px] xl:overflow-hidden">
      <aside className="flex shrink-0 flex-row items-center overflow-hidden border-b xl:flex-col xl:items-stretch xl:border-r xl:border-b-0">
        <div className="flex items-center gap-2 p-3">
          <Button
            variant="ghost"
            size="icon-sm"
            nativeButton={false}
            render={<Link to="/agents/$agentId" params={{ agentId }} aria-label="Back to the builder" />}
          >
            <ArrowLeft className="size-4" />
          </Button>
          <Badge variant="outline" className="font-normal">
            live v{version}
          </Badge>
        </div>
        <div className="flex flex-1 items-center gap-3 p-3 xl:flex-col xl:justify-center xl:gap-4 xl:p-6 xl:text-center">
          <Orb state={state.orb} level={state.level} size={wide ? 220 : 64} />
          <h1 className="text-lg font-semibold xl:text-2xl">{name}</h1>
          <p className="text-muted-foreground text-sm" aria-live="polite">
            {ORB_LABEL[state.orb]}
            {state.stepId && labels[state.stepId] ? ` · ${labels[state.stepId]}` : ''}
          </p>
        </div>
      </aside>
      <main className="flex h-[70vh] shrink-0 flex-col xl:h-auto xl:min-h-0 xl:shrink">
        <header className="flex items-center justify-end gap-1 border-b px-4 py-2">
          <Button
            variant="ghost"
            size="sm"
            aria-pressed={state.speakReplies}
            onClick={() => dispatch({ type: 'speak', on: !state.speakReplies })}
          >
            {state.speakReplies ? <Volume2 className="size-4" /> : <VolumeX className="size-4" />}
            {state.speakReplies ? 'Replies spoken' : 'Replies muted'}
          </Button>
          {call.active ? (
            <Button variant="destructive" size="sm" onClick={call.end}>
              <PhoneOff className="size-4" /> End call
            </Button>
          ) : (
            <Button
              variant="outline"
              size="sm"
              disabled={state.ended}
              onClick={() => {
                setError(null)
                reader.current?.stop()
                void call.start()
              }}
            >
              <Phone className="size-4" /> Call
            </Button>
          )}
          <Button variant="ghost" size="sm" onClick={newChat}>
            <RotateCcw className="size-4" /> New chat
          </Button>
        </header>
        <Lines lines={state.lines} ended={state.ended} />
        {error && (
          <p role="alert" className="text-destructive px-6 pb-2 text-sm">
            {error}
          </p>
        )}
        <form onSubmit={send} className="flex items-center gap-2 border-t p-3">
          <Button
            type="button"
            size="icon"
            variant={mic.state === 'recording' ? 'destructive' : 'outline'}
            aria-label={mic.state === 'recording' ? 'Stop and send' : 'Talk'}
            aria-pressed={mic.state === 'recording'}
            title="Talk (or hold Space in an empty message box)"
            disabled={!open || state.ended || call.active || mic.state === 'transcribing'}
            onClick={() => {
              if (mic.state === 'recording') return mic.stop()
              setError(null)
              reader.current?.stop()
              void mic.start()
            }}
          >
            {mic.state === 'transcribing' ? (
              <Loader2 className="size-4 motion-safe:animate-spin" />
            ) : (
              <Mic className="size-4" />
            )}
          </Button>
          <Input
            aria-label="Message"
            placeholder={
              call.active
                ? 'On a call. End call to type again.'
                : state.ended
                  ? 'The chat has ended. Start a new chat.'
                  : open
                    ? 'Type, or hold Space to talk'
                    : 'Connecting…'
            }
            value={text}
            disabled={state.ended || call.active}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              // Hold Space in an empty box to talk (FR-4).
              if (e.key !== ' ' || text || !open || mic.state === 'transcribing') return
              e.preventDefault()
              if (!e.repeat && mic.state === 'idle') {
                reader.current?.stop()
                void mic.start()
              }
            }}
            onKeyUp={(e) => {
              if (e.key === ' ' && mic.state === 'recording') mic.stop()
            }}
          />
          <Button
            type="submit"
            size="icon"
            aria-label="Send"
            disabled={!open || !text.trim() || state.ended || call.active}
          >
            <Send className="size-4" />
          </Button>
        </form>
      </main>
      <div className="shrink-0 border-t p-4 xl:min-h-0 xl:border-t-0 xl:border-l">
        <Panel cards={state.cards} onChoice={say} />
      </div>
    </div>
  )
}

// Memoised: the level updates the page many times a second while audio plays.
const Lines = memo(function Lines({ lines, ended }: { lines: ChatLine[]; ended: boolean }) {
  const end = useRef<HTMLDivElement>(null)
  const last = lines.at(-1)
  useEffect(() => {
    void end.current?.scrollIntoView?.({ block: 'end' })
  }, [lines.length, last?.text])
  return (
    <ol aria-label="Conversation" className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-6">
      {lines.map((l) =>
        l.who === 'note' ? (
          <li key={l.id} className="text-muted-foreground self-center text-xs">
            {l.text}
          </li>
        ) : (
          <li
            key={l.id}
            data-who={l.who}
            className={cn(
              'max-w-[80%] rounded-2xl px-4 py-2',
              l.who === 'you' ? 'bg-secondary self-end' : 'bg-primary text-primary-foreground self-start',
            )}
          >
            {l.text}
          </li>
        ),
      )}
      {ended && (
        <li role="status" className="text-muted-foreground self-center pt-2 text-sm">
          The agent ended the chat.
        </li>
      )}
      <div ref={end} />
    </ol>
  )
})

/** Three columns from 1280px (live-chat FR-16); narrower, the orb shrinks into the header. */
function useWide(): boolean {
  const query = '(min-width: 1280px)'
  const [wide, setWide] = useState(() => (window.matchMedia ? window.matchMedia(query).matches : true))
  useEffect(() => {
    if (!window.matchMedia) return
    const m = window.matchMedia(query)
    const on = () => setWide(m.matches)
    m.addEventListener('change', on)
    return () => m.removeEventListener('change', on)
  }, [])
  return wide
}
