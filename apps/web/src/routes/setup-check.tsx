import { Check, Minus, X } from 'lucide-react'
import { toast } from 'sonner'
import { useSetupCheck } from '@/api/llm'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

/** The icon for a stage: done, failed or skipped because an earlier stage it needs failed. */
function StageIcon({ status }: { status: string }) {
  if (status === 'ok') return <Check className="size-4 text-emerald-600 dark:text-emerald-400" />
  if (status === 'failed') return <X className="text-destructive size-4" />
  return <Minus className="text-muted-foreground size-4" />
}

/** Settings card: the owner runs the setup check and reads each stage's latency (reference-stack FR-1, FR-2). */
export function SetupCheckCard({ isOwner }: { isOwner: boolean }) {
  const check = useSetupCheck()
  const result = check.data
  return (
    <Card>
      <CardHeader>
        <CardTitle>Setup check</CardTitle>
        <CardDescription>
          Runs one voice turn through the stack: Kokoro says a line, Whisper hears it, the model answers,
          Kokoro says the answer. It takes a few seconds.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            disabled={!isOwner || check.isPending}
            onClick={() => check.mutate(undefined, { onError: (e) => toast.error(e.message) })}
          >
            {check.isPending ? 'Checking…' : 'Run setup check'}
          </Button>
          {result && (
            <span
              role="status"
              className={
                result.ok ? 'text-sm text-emerald-600 dark:text-emerald-400' : 'text-destructive text-sm'
              }
            >
              {result.ok
                ? `All stages ok in ${(result.total_ms / 1000).toFixed(1)} s. Model: ${result.model}.`
                : 'Some stages need attention.'}
            </span>
          )}
        </div>
        {result && (
          <ul className="flex flex-col gap-1.5">
            {result.stages.map((stage) => (
              <li key={stage.id} className="bg-muted flex items-center gap-2 rounded-md px-2.5 py-2">
                <StageIcon status={stage.status} />
                <div className="min-w-0 flex-1">
                  <span className="block text-sm">{stage.label}</span>
                  {stage.detail && (
                    <span className="text-muted-foreground block text-[11px]">{stage.detail}</span>
                  )}
                </div>
                <span className="text-muted-foreground text-xs">
                  {stage.status === 'skipped' ? 'skipped' : `${stage.ms ?? 0} ms`}
                </span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}
