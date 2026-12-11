"use client";

import { useSearchParams } from "next/navigation";

/** Confirms an account deletion after the redirect from Settings. */
export function DeletedNotice() {
  const params = useSearchParams();
  if (params.get("deleted") !== "1") return null;
  return (
    <div role="status" className="bg-muted px-4 py-2 text-center text-sm">
      Your account and all of its data have been deleted.
    </div>
  );
}
