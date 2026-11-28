import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { KeyRound, ShieldCheck } from 'lucide-react'
import { toast } from 'sonner'
import { toolTemplatesQuery, useCreateFromTemplate } from '@/api/tools'
import { Badge } from '@/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'

/** Start a tool from a ready-made template (spec/tools FR-4). */
export function GalleryDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { data: templates = [] } = useQuery({ ...toolTemplatesQuery, enabled: open })
  const create = useCreateFromTemplate()
  const navigate = useNavigate()
  const add = (id: string) =>
    create.mutate(id, {
      onSuccess: (t) => {
        onOpenChange(false)
        void navigate({ to: '/tools/$toolId', params: { toolId: t.id } })
      },
      onError: (e) => toast.error(e.message),
    })
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>Add from the gallery</DialogTitle>
          <DialogDescription>
            Ready-made tools for common services. You only add your key, then try it.
          </DialogDescription>
        </DialogHeader>
        <ul className="grid gap-3 sm:grid-cols-2">
          {templates.map((t) => (
            <li key={t.id}>
              <button
                type="button"
                disabled={create.isPending}
                onClick={() => add(t.id)}
                className="hover:bg-muted/60 focus-visible:ring-ring flex h-full w-full flex-col gap-1.5 rounded-lg border p-3 text-left outline-none focus-visible:ring-2 disabled:opacity-60"
                aria-label={`${t.service}: ${t.title}`}
              >
                <span className="text-muted-foreground text-xs font-medium">{t.service}</span>
                <span className="font-medium">{t.title}</span>
                <span className="text-muted-foreground text-xs">{t.summary}</span>
                <span className="mt-auto flex flex-wrap gap-1 pt-1">
                  {t.definition.confirm && (
                    <Badge variant="outline" className="gap-1">
                      <ShieldCheck className="size-3" /> confirm first
                    </Badge>
                  )}
                  {t.secrets.length > 0 && (
                    <Badge variant="outline" className="gap-1">
                      <KeyRound className="size-3" />{' '}
                      {t.secrets.length === 1 ? '1 key' : `${t.secrets.length} keys`}
                    </Badge>
                  )}
                </span>
              </button>
            </li>
          ))}
        </ul>
      </DialogContent>
    </Dialog>
  )
}
