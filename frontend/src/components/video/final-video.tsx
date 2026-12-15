import { Download } from "lucide-react";
import { Card, Notice } from "@/components/ui";
import { assetUrl } from "@/lib/api-client";
import type { Asset } from "@/types";

export function FinalVideo({ asset, assets }: { asset: Asset; assets: Asset[] }) {
  return (
    <Card className="space-y-3">
      <video data-testid="final-video" controls playsInline className="max-h-[70vh] w-full rounded-lg bg-black" src={assetUrl(asset.id, true)} />
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <span className="text-slate-600">
          {asset.width}×{asset.height} · {asset.duration?.toFixed(1)}s · {(asset.file_size / 1048576).toFixed(1)} MB
        </span>
        <a href={assetUrl(asset.id)} className="inline-flex items-center gap-2 rounded-lg bg-brand px-4 py-2 font-medium text-white">
          <Download size={16} aria-hidden /> Download MP4
        </a>
      </div>
      {assets.some((a) => a.provider.startsWith("mock")) &&
        <Notice>This video contains synthetic mock media, not AI-generated footage.</Notice>}
      <details className="text-sm">
        <summary className="cursor-pointer">All assets ({assets.length})</summary>
        <ul className="mt-2 space-y-1">
          {assets.map((a) => (
            <li key={a.id}><a className="text-brand underline" href={assetUrl(a.id)}>{a.file_name}</a>
              <span className="text-slate-500"> · {a.asset_type} · {a.provider}</span></li>
          ))}
        </ul>
      </details>
    </Card>
  );
}
