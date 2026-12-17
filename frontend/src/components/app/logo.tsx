import { ScanSearch } from "lucide-react";
import Link from "next/link";

export function Logo({ href = "/" }: { href?: string }) {
  return (
    <Link href={href} className="flex shrink-0 items-center gap-2.5 whitespace-nowrap text-[15px] font-semibold tracking-tight">
      <span className="grid size-7 place-items-center rounded-lg bg-primary text-primary-foreground">
        <ScanSearch className="size-4" aria-hidden />
      </span>
      <span>Placement Analyzer</span>
    </Link>
  );
}
