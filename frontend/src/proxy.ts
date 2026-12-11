import { NextResponse, type NextRequest } from "next/server";

/**
 * Optimistic check only: the CSRF cookie (path "/") exists while a session does.
 * The access cookie is scoped to /api and isn't visible here. The real check is
 * the API itself, which answers 401 and makes the client redirect to /login.
 */
const PROTECTED = ["/dashboard", "/resumes", "/jobs", "/analyses", "/roadmaps", "/interviews", "/settings"];

export function hasSessionCookie(request: NextRequest): boolean {
  return Boolean(
    request.cookies.get("__Secure-csrf_token")?.value || request.cookies.get("csrf_token")?.value,
  );
}

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const isProtected = PROTECTED.some((p) => pathname === p || pathname.startsWith(`${p}/`));
  if (isProtected && !hasSessionCookie(request)) {
    const url = request.nextUrl.clone();
    url.pathname = "/login";
    url.search = `?next=${encodeURIComponent(pathname + search)}`;
    return NextResponse.redirect(url);
  }
  return NextResponse.next();
}

export const config = {
  // Never run for the API (bodies must stream untouched) or static assets.
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|ico|txt)$).*)"],
};
