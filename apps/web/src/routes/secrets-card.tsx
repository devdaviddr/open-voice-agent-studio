import { useState, type FormEvent } from 'react'
import { useQuery } from '@tanstack/react-query'
import { KeyRound, Trash2 } from 'lucide-react'
import { toast } from 'sonner'
import { secretsQuery, useCreateSecret, useDeleteSecret, useReplaceSecret } from '@/api/secrets'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'

const SECRET_NAME = /^[A-Z][A-Z0-9_]{0,63}$/
const when = (iso?: string | null) => (iso ? new Date(iso).toLocaleDateString() : 'never')

/** Write-only values tools use as {{secrets.NAME}} (spec/tools FR-1). */
export function SecretsCard({ isOwner }: { isOwner: boolean }) {
  const { data: secrets = [] } = useQuery(secretsQuery)
  const create = useCreateSecret()
  const replace = useReplaceSecret()
  const del = useDeleteSecret()
  const [name, setName] = useState('')
  const [value, setValue] = useState('')
  const [replacing, setReplacing] = useState<string | null>(null)
  const [newValue, setNewValue] = useState('')
  const fail = (e: Error) => toast.error(e.message)

  function add(e: FormEvent) {
    e.preventDefault()
    create.mutate(
      { name, value },
      {
        onSuccess: () => {
          toast.success(`Saved ${name}`)
          setName('')
          setValue('')
        },
        onError: fail,
      },
    )
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Secrets</CardTitle>
        <CardDescription>
          API keys and tokens for tools. Use them as <code>{'{{secrets.NAME}}'}</code> in a tool's URL,
          headers or body. Values are encrypted and can be replaced, never read back.
        </CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {secrets.length > 0 && (
          <ul className="divide-y rounded-md border">
            {secrets.map((s) => (
              <li key={s.name} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
                <KeyRound className="text-muted-foreground size-4" />
                <code className="font-medium">{s.name}</code>
                <span className="text-muted-foreground text-xs">
                  updated {when(s.updated_at)} · last used {when(s.last_used_at)}
                </span>
                {isOwner && (
                  <span className="ml-auto flex items-center gap-1">
                    {replacing === s.name ? (
                      <form
                        className="flex gap-1"
                        onSubmit={(e) => {
                          e.preventDefault()
                          replace.mutate(
                            { name: s.name, value: newValue },
                            {
                              onSuccess: () => {
                                toast.success(`Replaced ${s.name}`)
                                setReplacing(null)
                                setNewValue('')
                              },
                              onError: fail,
                            },
                          )
                        }}
                      >
                        <Input
                          type="password"
                          autoComplete="off"
                          aria-label={`New value for ${s.name}`}
                          className="h-7 w-48"
                          value={newValue}
                          onChange={(e) => setNewValue(e.target.value)}
                        />
                        <Button size="sm" type="submit" disabled={!newValue}>
                          Save
                        </Button>
                        <Button size="sm" variant="ghost" type="button" onClick={() => setReplacing(null)}>
                          Cancel
                        </Button>
                      </form>
                    ) : (
                      <Button size="sm" variant="ghost" onClick={() => setReplacing(s.name)}>
                        Replace
                      </Button>
                    )}
                    <Button
                      size="icon-sm"
                      variant="ghost"
                      aria-label={`Delete ${s.name}`}
                      onClick={() => del.mutate(s.name, { onError: fail })}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        {isOwner ? (
          <form onSubmit={add} className="flex flex-wrap items-end gap-2">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="secret-name">Name</Label>
              <Input
                id="secret-name"
                placeholder="CALCOM_API_KEY"
                className="w-56 font-mono"
                value={name}
                onChange={(e) => setName(e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, '_'))}
              />
            </div>
            <div className="flex min-w-56 flex-1 flex-col gap-1.5">
              <Label htmlFor="secret-value">Value</Label>
              <Input
                id="secret-value"
                type="password"
                autoComplete="off"
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
            </div>
            <Button type="submit" disabled={!SECRET_NAME.test(name) || !value || create.isPending}>
              Add secret
            </Button>
          </form>
        ) : (
          <p className="text-muted-foreground text-sm">Only the workspace owner can add or change secrets.</p>
        )}
      </CardContent>
    </Card>
  )
}
