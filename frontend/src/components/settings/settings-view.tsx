"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Laptop, Loader2, LogOut, Monitor, Moon, Sun } from "lucide-react";
import { useTheme } from "next-themes";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { ConfirmButton, ErrorState, LoadingBlock, PageHeader, formatDate } from "@/components/app/common";
import { TextField } from "@/components/app/form-field";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { useMe } from "@/hooks/use-me";
import { auth, users } from "@/lib/api/endpoints";
import { errorMessage, fieldErrors } from "@/lib/api/errors";
import type { ThemePreference, UserResponse } from "@/lib/api/types";
import { keys } from "@/lib/query";
import { changePasswordSchema } from "@/lib/validation";

const profileSchema = z.object({ full_name: z.string().trim().min(1, "Enter your name.").max(120) });

function Profile({ me }: { me: UserResponse }) {
  const queryClient = useQueryClient();
  const form = useForm<z.infer<typeof profileSchema>>({
    resolver: zodResolver(profileSchema),
    defaultValues: { full_name: me.full_name },
  });
  const submit = form.handleSubmit(async (values) => {
    try {
      const user = await users.update({ full_name: values.full_name });
      queryClient.setQueryData(keys.me, user);
      form.reset({ full_name: user.full_name });
      toast.success("Profile saved.");
    } catch (err) {
      toast.error(errorMessage(err));
    }
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Profile</CardTitle>
        <CardDescription>
          {me.email} · {me.is_verified ? "verified" : "not verified"} · member since {formatDate(me.created_at)}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="max-w-sm space-y-4" noValidate>
          <TextField id="full_name" label="Name" autoComplete="name" error={form.formState.errors.full_name} {...form.register("full_name")} />
          <Button type="submit" disabled={!form.formState.isDirty || form.formState.isSubmitting}>Save</Button>
        </form>
      </CardContent>
    </Card>
  );
}

function Appearance() {
  const queryClient = useQueryClient();
  const { theme, setTheme } = useTheme();
  const options: { value: ThemePreference; label: string; icon: typeof Sun }[] = [
    { value: "system", label: "Match my device", icon: Monitor },
    { value: "light", label: "Light", icon: Sun },
    { value: "dark", label: "Dark", icon: Moon },
  ];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Appearance</CardTitle>
        <CardDescription>Saved to your account, so it follows you to other devices.</CardDescription>
      </CardHeader>
      <CardContent>
        <RadioGroup
          aria-label="Theme"
          value={theme ?? "system"}
          onValueChange={(value) => {
            setTheme(value);
            users.update({ theme_preference: value as ThemePreference }).then(
              (user) => queryClient.setQueryData(keys.me, user),
              (err) => toast.error(errorMessage(err)),
            );
          }}
          className="grid gap-2 sm:grid-cols-3"
        >
          {options.map((o) => (
            <Label key={o.value} htmlFor={`theme-${o.value}`} className="flex cursor-pointer items-center gap-2 rounded-lg border p-3 font-normal has-[[data-state=checked]]:border-primary">
              <RadioGroupItem id={`theme-${o.value}`} value={o.value} />
              <o.icon className="size-4" aria-hidden /> {o.label}
            </Label>
          ))}
        </RadioGroup>
      </CardContent>
    </Card>
  );
}

function ChangePassword() {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const form = useForm<z.infer<typeof changePasswordSchema>>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: { current: "", password: "", confirm: "" },
  });
  const { errors, isSubmitting } = form.formState;
  const submit = form.handleSubmit(async (values) => {
    setError(null);
    try {
      await users.changePassword(values.current, values.password);
      form.reset();
      await queryClient.invalidateQueries({ queryKey: keys.sessions });
      toast.success("Password changed. Your other devices were signed out.");
    } catch (err) {
      const fields = fieldErrors(err);
      if (fields.new_password) form.setError("password", { message: fields.new_password });
      setError(errorMessage(err));
    }
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Password</CardTitle>
        <CardDescription>Changing it signs out every other device.</CardDescription>
      </CardHeader>
      <CardContent>
        <form onSubmit={submit} className="max-w-sm space-y-4" noValidate>
          <TextField id="current" type="password" label="Current password" autoComplete="current-password" error={errors.current} {...form.register("current")} />
          <TextField id="new-password" type="password" label="New password" autoComplete="new-password" description="At least 10 characters." error={errors.password} {...form.register("password")} />
          <TextField id="confirm" type="password" label="Confirm new password" autoComplete="new-password" error={errors.confirm} {...form.register("confirm")} />
          {error ? (
            <Alert variant="destructive" role="alert"><AlertDescription>{error}</AlertDescription></Alert>
          ) : null}
          <Button type="submit" disabled={isSubmitting}>
            {isSubmitting ? <Loader2 className="animate-spin" aria-hidden /> : null}
            Change password
          </Button>
        </form>
      </CardContent>
    </Card>
  );
}

function describeAgent(ua: string | null): string {
  if (!ua) return "Unknown device";
  const browser = /Edg\//.test(ua) ? "Edge" : /Chrome\//.test(ua) ? "Chrome" : /Firefox\//.test(ua) ? "Firefox" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const os = /Windows/.test(ua) ? "Windows" : /Mac OS X/.test(ua) ? "macOS" : /Android/.test(ua) ? "Android" : /iPhone|iPad/.test(ua) ? "iOS" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

function Sessions() {
  const queryClient = useQueryClient();
  const sessions = useQuery({ queryKey: keys.sessions, queryFn: users.sessions });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Where you&apos;re signed in</CardTitle>
        <CardDescription>Sign out any device you don&apos;t recognise, then change your password.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {sessions.isError ? (
          <ErrorState error={sessions.error} onRetry={() => sessions.refetch()} />
        ) : !sessions.data ? (
          <LoadingBlock rows={2} />
        ) : (
          <ul className="divide-y">
            {sessions.data.map((s) => (
              <li key={s.id} className="flex items-center gap-3 py-3">
                <Laptop className="size-5 shrink-0 text-muted-foreground" aria-hidden />
                <div className="min-w-0 flex-1 text-sm">
                  <p className="font-medium">
                    {describeAgent(s.user_agent)} {s.current ? <Badge variant="secondary" className="ml-1">This device</Badge> : null}
                  </p>
                  <p className="text-xs text-muted-foreground">
                    {s.ip_address ?? "Unknown IP"} · signed in {formatDate(s.started_at, true)} · last active {formatDate(s.last_active_at, true)}
                  </p>
                </div>
                {!s.current ? (
                  <ConfirmButton
                    title="Sign out this device?"
                    description="It will need to sign in again."
                    confirmLabel="Sign out"
                    variant="outline"
                    size="sm"
                    onConfirm={async () => {
                      try {
                        await users.revokeSession(s.id);
                        await sessions.refetch();
                        toast.success("Device signed out.");
                      } catch (err) {
                        toast.error(errorMessage(err));
                      }
                    }}
                  >
                    Sign out
                  </ConfirmButton>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        <ConfirmButton
          title="Sign out everywhere?"
          description="Every device, including this one, is signed out."
          confirmLabel="Sign out everywhere"
          variant="outline"
          onConfirm={async () => {
            try {
              await auth.logoutAll();
            } catch (err) {
              toast.error(errorMessage(err));
              return;
            }
            queryClient.clear();
            // A full page load (not router.push) after the session ends drops all in-memory
            // state, including document content held by components, not just the query cache.
            // eslint-disable-next-line @next/next/no-location-assign-relative-destination
            window.location.assign("/login");
          }}
        >
          <LogOut aria-hidden /> Sign out everywhere
        </ConfirmButton>
      </CardContent>
    </Card>
  );
}

function DangerZone() {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const remove = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password) return setError("Enter your password to confirm.");
    setBusy(true);
    setError(null);
    try {
      await users.deleteAccount(password);
      queryClient.clear();
      // A full page load (not router.push) after the session ends drops all in-memory
      // state, including document content held by components, not just the query cache.
      // eslint-disable-next-line @next/next/no-location-assign-relative-destination
      window.location.assign("/?deleted=1");
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  };
  return (
    <Card className="border-destructive/40">
      <CardHeader>
        <CardTitle>Delete account</CardTitle>
        <CardDescription>
          Permanently deletes your account, resumes, job descriptions, analyses, roadmaps, interviews, stored files and
          search index. This can&apos;t be undone. A minimal security log (without your documents) is kept.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <Dialog open={open} onOpenChange={(o) => { setOpen(o); setPassword(""); setError(null); }}>
          <DialogTrigger asChild>
            <Button variant="destructive">Delete my account</Button>
          </DialogTrigger>
          <DialogContent>
            <form onSubmit={remove} className="space-y-4" noValidate>
              <DialogHeader>
                <DialogTitle>Delete your account?</DialogTitle>
                <DialogDescription>Everything is deleted permanently. Enter your password to confirm.</DialogDescription>
              </DialogHeader>
              <TextField
                id="delete-password"
                type="password"
                label="Password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                error={error ? { message: error } : undefined}
              />
              <DialogFooter>
                <Button type="submit" variant="destructive" disabled={busy}>
                  {busy ? <Loader2 className="animate-spin" aria-hidden /> : null}
                  Delete everything
                </Button>
              </DialogFooter>
            </form>
          </DialogContent>
        </Dialog>
      </CardContent>
    </Card>
  );
}

export function SettingsView() {
  const me = useMe();
  if (me.isError) return <ErrorState error={me.error} onRetry={() => me.refetch()} />;
  if (!me.data) return <LoadingBlock rows={4} />;
  return (
    <div className="space-y-6">
      <PageHeader title="Settings" />
      <Profile me={me.data} />
      <Appearance />
      <ChangePassword />
      <Sessions />
      <Card>
        <CardHeader>
          <CardTitle>Privacy</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-muted-foreground">
          <p>Your documents are visible only to your account. This app doesn&apos;t train any model on them.</p>
          <p>
            When AI features are enabled, the relevant excerpts are sent to the configured AI provider to write
            explanations, questions and feedback, under that provider&apos;s API data policy. Scores are always
            calculated by fixed rules on our server.
          </p>
          <p>Deleting a document removes its file, extracted text and search index. Deleting your account removes everything.</p>
        </CardContent>
      </Card>
      <DangerZone />
    </div>
  );
}
