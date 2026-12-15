"use client";

import { useQuery } from "@tanstack/react-query";
import { Film } from "lucide-react";
import Link from "next/link";
import { Badge, Card, Loading, Notice } from "@/components/ui";
import { api, assetUrl } from "@/lib/api-client";
import { isActive } from "@/lib/status";
import type { ProjectPage } from "@/types";

export function ProjectList({ limit = 50 }: { limit?: number }) {
  const { data, error, isLoading } = useQuery({
    queryKey: ["projects", limit],
    queryFn: () => api<ProjectPage>(`/projects?limit=${limit}`),
    refetchInterval: (q) => (q.state.data?.items.some((i) => isActive(i.job?.status)) ? 4000 : false),
  });
  if (isLoading) return <Loading />;
  if (error) return <Notice kind="error">{error.message}</Notice>;
  if (!data?.items.length) return <Notice>No videos yet. Create your first one.</Notice>;
  return (
    <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {data.items.map(({ project, job, final_asset }) => (
        <li key={project.id}>
          <Link href={`/projects/${project.id}`} className="block rounded-xl focus-visible:outline focus-visible:outline-brand">
            <Card className="h-full space-y-2 hover:border-brand">
              <div className="flex aspect-video items-center justify-center overflow-hidden rounded-lg bg-slate-900">
                {final_asset
                  ? <video muted preload="metadata" className="h-full w-full object-contain" src={assetUrl(final_asset.id, true)} />
                  : <Film className="text-slate-500" aria-hidden />}
              </div>
              <h3 className="truncate font-semibold">{project.title}</h3>
              <div className="flex items-center justify-between text-xs text-slate-500">
                <Badge status={job?.status ?? project.status} />
                <span>{project.aspect_ratio} · {project.video_type}</span>
              </div>
              {isActive(job?.status) && <p className="truncate text-xs text-slate-500">{job?.current_step}</p>}
            </Card>
          </Link>
        </li>
      ))}
    </ul>
  );
}
