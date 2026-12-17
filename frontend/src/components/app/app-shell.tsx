"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import {
  BarChart3,
  Briefcase,
  FileText,
  LayoutDashboard,
  ListChecks,
  LogOut,
  Map,
  Menu,
  MessagesSquare,
  Settings,
  type LucideIcon,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useTheme } from "next-themes";
import { Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import { toast } from "sonner";

import { ErrorState } from "@/components/app/common";
import { Logo } from "@/components/app/logo";
import { ThemeToggle } from "@/components/app/theme-toggle";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Sheet, SheetContent, SheetTitle, SheetTrigger } from "@/components/ui/sheet";
import { Skeleton } from "@/components/ui/skeleton";
import { useMe } from "@/hooks/use-me";
import { onSessionEnded } from "@/lib/api/client";
import { auth, users } from "@/lib/api/endpoints";
import { errorMessage } from "@/lib/api/errors";
import type { UserResponse } from "@/lib/api/types";
import { cn } from "@/lib/utils";

interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
}

const NAV: { group: string | null; items: NavItem[] }[] = [
  { group: null, items: [{ href: "/dashboard", label: "Dashboard", icon: LayoutDashboard }] },
  {
    group: "Documents",
    items: [
      { href: "/resumes", label: "Resumes", icon: FileText },
      { href: "/jobs", label: "Job descriptions", icon: Briefcase },
    ],
  },
  {
    group: "Insights",
    items: [
      { href: "/analyses", label: "Analyses", icon: BarChart3 },
      { href: "/roadmaps", label: "Roadmaps", icon: Map },
    ],
  },
  {
    group: "Practice",
    items: [
      { href: "/interviews/questions", label: "Question library", icon: ListChecks },
      { href: "/interviews", label: "Mock interviews", icon: MessagesSquare },
    ],
  },
  { group: "Account", items: [{ href: "/settings", label: "Settings", icon: Settings }] },
];

function isActive(pathname: string, href: string): boolean {
  if (href === "/interviews") {
    return pathname === "/interviews" || /^\/interviews\/(?!questions)/.test(pathname);
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}

function NavLinks({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  return <NavList pathname={pathname} onNavigate={onNavigate} />;
}

function NavList({ pathname, onNavigate }: { pathname: string | null; onNavigate?: () => void }) {
  return (
    <nav aria-label="Main" className="flex flex-col gap-4.5 pb-4">
      {NAV.map(({ group, items }) => (
        <div key={group ?? "home"} className="flex flex-col gap-0.5">
          {group ? <p className="label-caps px-2.5 pb-1.5">{group}</p> : null}
          {items.map(({ href, label, icon: Icon }) => {
            const active = pathname ? isActive(pathname, href) : false;
            return (
              <Link
                key={href}
                href={href}
                onClick={onNavigate}
                aria-current={active ? "page" : undefined}
                className={cn(
                  "flex h-8.5 items-center gap-2.5 rounded-[7px] px-2.5 text-[13.5px] transition-colors",
                  active
                    ? "bg-sidebar-accent font-medium text-foreground"
                    : "text-muted-foreground hover:bg-sidebar-accent hover:text-foreground",
                )}
              >
                <Icon className="size-4" aria-hidden />
                {label}
              </Link>
            );
          })}
        </div>
      ))}
    </nav>
  );
}

function Nav({ onNavigate }: { onNavigate?: () => void }) {
  return (
    <Suspense fallback={<NavList pathname={null} />}>
      <NavLinks onNavigate={onNavigate} />
    </Suspense>
  );
}

function Breadcrumb() {
  const pathname = usePathname();
  const current = NAV.flatMap((g) => g.items).find((i) => isActive(pathname, i.href));
  if (!current) return null;
  const atRoot = pathname === current.href;
  return (
    <nav aria-label="Breadcrumb" className="hidden text-[13.5px] lg:block">
      <ol className="flex items-center gap-3">
        <li className="text-muted-foreground">Workspace</li>
        <li aria-hidden className="text-border">/</li>
        <li className="font-medium">
          {atRoot ? (
            <span aria-current="page">{current.label}</span>
          ) : (
            <Link href={current.href} className="hover:text-brand">{current.label}</Link>
          )}
        </li>
      </ol>
    </nav>
  );
}

function VerifyBanner() {
  const resend = useMutation({
    mutationFn: auth.resendVerification,
    onSuccess: (data) => toast.success(data.message),
    onError: (error) => toast.error(errorMessage(error)),
  });
  return (
    <Alert className="mb-6">
      <AlertDescription className="flex flex-wrap items-center justify-between gap-2">
        <span>
          Verify your email to upload resumes and run analyses. Check your inbox for the link.
        </span>
        <Button size="sm" variant="outline" disabled={resend.isPending} onClick={() => resend.mutate()}>
          Resend email
        </Button>
      </AlertDescription>
    </Alert>
  );
}

function UserMenu({ user }: { user: UserResponse }) {
  const queryClient = useQueryClient();
  const logout = useMutation({
    mutationFn: auth.logout,
    onSettled: () => {
      queryClient.clear();
      // A full page load (not router.push) after the session ends drops all in-memory
      // state, including document content held by components, not just the query cache.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/login");
    },
  });
  const initials = user.full_name
    .split(/\s+/)
    .map((p) => p[0])
    .join("")
    .slice(0, 2)
    .toUpperCase();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" className="h-8.5 gap-2 pr-2.5 pl-1" aria-label="Account menu">
          <span className="grid size-6.5 place-items-center rounded-md bg-brand/10 text-[11px] font-semibold text-brand">
            {initials}
          </span>
          <span className="hidden max-w-40 truncate text-[13px] sm:inline">{user.full_name}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuLabel className="font-normal">
          <div className="truncate text-sm font-medium">{user.full_name}</div>
          <div className="truncate text-xs text-muted-foreground">{user.email}</div>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link href="/settings">
            <Settings aria-hidden /> Settings
          </Link>
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={() => logout.mutate()} disabled={logout.isPending}>
          <LogOut aria-hidden /> Log out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const me = useMe();
  const { setTheme } = useTheme();
  const themeSynced = useRef(false);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    onSessionEnded((code) => {
      queryClient.clear();
      const next = window.location.pathname + window.location.search;
      // A full page load (not router.push) after the session ends drops all in-memory
      // state, including document content held by components, not just the query cache.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign(
        `/login?next=${encodeURIComponent(next)}&reason=${encodeURIComponent(code)}`,
      );
    });
    return () => onSessionEnded(null);
  }, [queryClient]);

  useEffect(() => {
    if (me.data && !themeSynced.current) {
      themeSynced.current = true;
      setTheme(me.data.theme_preference);
    }
  }, [me.data, setTheme]);

  const saveTheme = (theme: "light" | "dark" | "system") => {
    users.update({ theme_preference: theme }).then(
      (user) => queryClient.setQueryData(["me"], user),
      () => undefined, // the local choice still applies
    );
  };

  return (
    <div className="flex min-h-dvh">
      <aside className="sticky top-0 hidden h-dvh w-62 shrink-0 flex-col overflow-y-auto border-r bg-sidebar px-3 py-4.5 lg:flex">
        <div className="mb-6 px-2">
          <Logo href="/dashboard" />
        </div>
        <Nav />
        <p className="mt-auto rounded-[10px] bg-muted p-3 text-xs leading-normal text-muted-foreground">
          Scores and feedback are estimates to help you prepare, not hiring decisions.
        </p>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-2 border-b bg-card/85 px-4 backdrop-blur sm:px-8">
          <Sheet open={menuOpen} onOpenChange={setMenuOpen}>
            <SheetTrigger asChild>
              <Button variant="ghost" size="icon" className="lg:hidden" aria-label="Open menu">
                <Menu aria-hidden />
              </Button>
            </SheetTrigger>
            <SheetContent side="left" className="w-72 p-4">
              <SheetTitle className="mb-4">
                <Logo href="/dashboard" />
              </SheetTitle>
              <Nav onNavigate={() => setMenuOpen(false)} />
            </SheetContent>
          </Sheet>
          <div className="lg:hidden">
            <Logo href="/dashboard" />
          </div>
          <Suspense fallback={null}>
            <Breadcrumb />
          </Suspense>
          <div className="ml-auto flex items-center gap-2">
            <ThemeToggle onChange={saveTheme} />
            {me.data ? <UserMenu user={me.data} /> : <Skeleton className="h-8 w-28" />}
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-[1180px] flex-1 px-4 py-6 sm:px-8 lg:py-9">
          {me.isError ? (
            <ErrorState error={me.error} onRetry={() => me.refetch()} />
          ) : me.data ? (
            <>
              {!me.data.is_verified ? <VerifyBanner /> : null}
              {children}
            </>
          ) : (
            <div className="space-y-4" aria-busy="true" aria-label="Loading">
              <Skeleton className="h-8 w-64" />
              <Skeleton className="h-40 w-full" />
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
