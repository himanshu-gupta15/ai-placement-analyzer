import { AlertTriangle, CheckCircle2, XCircle } from "lucide-react";

import { scoreBand } from "@/components/analyses/shared";
import { TINT } from "@/components/app/common";
import { Badge } from "@/components/ui/badge";

const ICON = { good: CheckCircle2, warning: AlertTriangle, critical: XCircle } as const;

/** "Strong match" and friends: icon, word and tint together. */
export function BandBadge({ score, className }: { score: number; className?: string }) {
  const band = scoreBand(score);
  const Icon = ICON[band.tone];
  return (
    <Badge variant="outline" className={`${TINT[band.tone]} ${className ?? ""}`}>
      <Icon aria-hidden /> {band.label}
    </Badge>
  );
}
