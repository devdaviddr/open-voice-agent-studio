import { Trash2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

/**
 * The Start step's initial values: variable name → expression, set when a call starts. The vet
 * clinic template keeps its Cal.com event type and time zone here (v1-launch T-4), so they have to
 * be editable on the canvas.
 */
export function StartValues({
  value,
  variables,
  onChange,
}: {
  value: Record<string, string>
  /** The agent's variable names, to offer the ones without a value yet. */
  variables: string[]
  onChange: (next: Record<string, string>) => void
}) {
  const unset = variables.filter((name) => !(name in value))
  return (
    <div className="flex flex-col gap-1.5">
      {Object.entries(value).map(([name, expr]) => (
        <div key={name} className="flex items-center gap-1.5">
          <label htmlFor={`start-set-${name}`} className="w-2/5 truncate font-mono text-xs" title={name}>
            {name}
          </label>
          <Input
            id={`start-set-${name}`}
            aria-label={name}
            className="h-7 font-mono text-xs"
            value={expr}
            onChange={(e) => onChange({ ...value, [name]: e.target.value })}
          />
          <Button
            variant="ghost"
            size="icon"
            className="size-7"
            aria-label={`Remove ${name}`}
            onClick={() => {
              const { [name]: _gone, ...rest } = value
              onChange(rest)
            }}
          >
            <Trash2 className="size-3.5" />
          </Button>
        </div>
      ))}
      {unset.length > 0 && (
        <select
          aria-label="Add an initial value"
          className="border-input h-7 rounded-md border bg-transparent px-2 text-xs"
          value=""
          onChange={(e) => e.target.value && onChange({ ...value, [e.target.value]: '' })}
        >
          <option value="">Add an initial value…</option>
          {unset.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      )}
    </div>
  )
}
