import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { apiError, json, mockFetch } from "@/test/fetch";
import { renderWithClient, router, setSearch } from "@/test/render";

import { LoginForm } from "./login-form";

beforeEach(() => {
  router.replace.mockReset();
  setSearch("");
});

describe("LoginForm", () => {
  it("validates before calling the API", async () => {
    const { fn } = mockFetch(() => json(200, {}));
    renderWithClient(<LoginForm />);
    await userEvent.click(screen.getByRole("button", { name: /log in/i }));
    expect(await screen.findByText(/valid email/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Email")).toHaveAttribute("aria-invalid", "true");
    expect(fn).not.toHaveBeenCalled();
  });

  it("logs in and goes to a safe next path only", async () => {
    setSearch("next=https://evil.test/");
    const { calls } = mockFetch(() => json(200, { user: { id: "u1", email: "a@b.co" } }));
    renderWithClient(<LoginForm />);
    await userEvent.type(screen.getByLabelText("Email"), "a@b.co");
    await userEvent.type(screen.getByLabelText("Password"), "correct horse");
    await userEvent.click(screen.getByRole("button", { name: /log in/i }));
    await waitFor(() => expect(router.replace).toHaveBeenCalledWith("/dashboard"));
    expect(calls[0].url).toBe("/api/v1/auth/login");
    expect(JSON.parse(String(calls[0].init.body))).toEqual({ email: "a@b.co", password: "correct horse" });
  });

  it("shows a friendly error for wrong credentials", async () => {
    mockFetch(() => apiError(401, "INVALID_CREDENTIALS"));
    renderWithClient(<LoginForm />);
    await userEvent.type(screen.getByLabelText("Email"), "a@b.co");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: /log in/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/don't match/);
    expect(router.replace).not.toHaveBeenCalled();
  });

  it("warns when the session was ended because a token was reused", () => {
    setSearch("reason=REFRESH_TOKEN_REUSED");
    mockFetch(() => json(200, {}));
    renderWithClient(<LoginForm />);
    expect(screen.getByText(/signed you out to protect your account/i)).toBeInTheDocument();
    expect(screen.getByText(/change your\s+password/i)).toBeInTheDocument();
  });
});
