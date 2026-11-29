import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from '@tanstack/react-router'
import { Copy, LayoutGrid, Plus, Trash2, Wrench } from 'lucide-react'
import { toast } from 'sonner'
import { useState } from 'react'
import {
  blankTool,
  toolStatsQuery,
  toolsQuery,
  useCreateTool,
  useDeleteTool,
  useDuplicateTool,
} from '@/api/tools'
import { PageHeader } from '@/components/layout/app-shell'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { GalleryDialog } from './tool-gallery'

const host = (url: string) => {
  try {
    return new URL(url.replace(/\{\{[^}]*\}\}/g, 'x')).host
  } catch {
    return url
  }
}

export function ToolsPage() {
  const { data: tools = [] } = useQuery(toolsQuery)
  const { data: stats = {} } = useQuery(toolStatsQuery)
  const [gallery, setGallery] = useState(false)
  const create = useCreateTool()
  const duplicate = useDuplicateTool()
  const del = useDeleteTool()
  const navigate = useNavigate()
  const fail = (e: Error) => toast.error(e.message)

  const newTool = () =>
    create.mutate(blankTool(tools.map((t) => t.definition.name)), {
      onSuccess: (t) => void navigate({ to: '/tools/$toolId', params: { toolId: t.id } }),
      onError: fail,
    })

  return (
    <>
      <PageHeader
        title="Tools"
        description="Let agents call the services you use: calendars, CRMs, messaging."
      >
        <Button variant="outline" onClick={() => setGallery(true)}>
          <LayoutGrid className="size-4" /> Add from gallery
        </Button>
        <Button onClick={newTool} disabled={create.isPending}>
          <Plus className="size-4" /> New tool
        </Button>
      </PageHeader>
      {tools.length === 0 ? (
        <div className="grid place-items-center px-8 py-24 text-center">
          <div className="flex max-w-sm flex-col items-center gap-3">
            <span className="bg-muted grid size-12 place-items-center rounded-xl">
              <Wrench className="text-muted-foreground size-6" />
            </span>
            <h2 className="font-medium">No tools yet</h2>
            <p className="text-muted-foreground text-sm">
              A tool is one call to a service, like "find free slots" or "send an SMS". Start from the gallery
              or create one, try it, then attach it to an agent.
            </p>
            <Button variant="outline" onClick={() => setGallery(true)}>
              <LayoutGrid className="size-4" /> Add from gallery
            </Button>
          </div>
        </div>
      ) : (
        <div className="overflow-x-auto px-8 py-4">
          <table className="w-full text-sm">
            <thead className="text-muted-foreground text-left text-xs">
              <tr className="border-b">
                <th className="py-2 font-medium">Tool</th>
                <th className="py-2 font-medium">Calls</th>
                <th className="py-2 font-medium">Status</th>
                <th className="py-2 font-medium">Last 7 days</th>
                <th className="py-2" />
              </tr>
            </thead>
            <tbody className="divide-y">
              {tools.map((t) => (
                <tr key={t.id} className="hover:bg-muted/50 align-top">
                  <td className="py-2">
                    <Link
                      to="/tools/$toolId"
                      params={{ toolId: t.id }}
                      className="font-mono font-medium underline-offset-2 hover:underline"
                    >
                      {t.definition.name}
                    </Link>
                    {t.definition.description && (
                      <p className="text-muted-foreground line-clamp-1 text-xs">{t.definition.description}</p>
                    )}
                  </td>
                  <td className="text-muted-foreground py-2 font-mono text-xs">
                    {t.definition.method} {host(t.definition.url)}
                  </td>
                  <td className="py-2">
                    {t.missing_secrets.length > 0 ? (
                      <Badge variant="destructive">needs {t.missing_secrets.join(', ')}</Badge>
                    ) : t.sample ? (
                      <Badge variant="secondary">tried</Badge>
                    ) : (
                      <Badge variant="outline">not tried</Badge>
                    )}
                  </td>
                  <td className="text-muted-foreground py-2 text-xs tabular-nums">
                    {stats[t.id]
                      ? `${stats[t.id].calls} calls · ${stats[t.id].failures} failed · ${stats[t.id].median_ms ?? '–'} ms`
                      : 'no calls'}
                  </td>
                  <td className="py-2 text-right whitespace-nowrap">
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Duplicate ${t.definition.name}`}
                      onClick={() => duplicate.mutate(t.id, { onError: fail })}
                    >
                      <Copy className="size-4" />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Delete ${t.definition.name}`}
                      onClick={() => del.mutate(t.id, { onError: fail })}
                    >
                      <Trash2 className="size-4" />
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <GalleryDialog open={gallery} onOpenChange={setGallery} />
    </>
  )
}
