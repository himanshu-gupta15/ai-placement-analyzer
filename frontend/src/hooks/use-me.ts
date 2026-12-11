"use client";

import { useQuery } from "@tanstack/react-query";

import { users } from "@/lib/api/endpoints";
import { keys } from "@/lib/query";

export function useMe() {
  return useQuery({ queryKey: keys.me, queryFn: ({ signal }) => users.me(signal), retry: false });
}
