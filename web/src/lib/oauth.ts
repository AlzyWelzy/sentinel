"use client";

import { useQuery } from "@tanstack/react-query";

import type { components } from "./api/schema";
import { api, errorText } from "./api/client";

export type ProviderId = components["schemas"]["ProviderOut"]["id"];

export const PROVIDER_NAMES: Record<ProviderId, string> = { google: "Google", github: "GitHub" };

const CSRF = { "X-Requested-With": "sentinel" };

/** The sign-in providers this installation has set up; none by default. */
export function useProviders() {
  return useQuery({
    queryKey: ["auth-providers"],
    staleTime: Infinity,
    queryFn: async () => {
      const { data, error } = await api.GET("/auth/providers");
      if (error) throw error;
      return data;
    },
  });
}

/** Off to the provider in this tab: sign in or sign up, then back to `next`. */
export async function signInWith(provider: ProviderId, next?: string | null): Promise<string> {
  const { data, error } = await api.POST("/auth/oauth/{provider}/start", {
    params: { path: { provider } },
    body: { next: next ?? null },
    headers: CSRF,
  });
  if (data) {
    window.location.assign(data.authorize_url);
    return "";
  }
  return errorText(error, "Couldn't start signing in");
}

/** Link a provider to the signed-in account; it comes back to /settings. */
export async function linkProvider(provider: ProviderId): Promise<string> {
  const { data, error } = await api.POST("/auth/oauth/{provider}/link", {
    params: { path: { provider } },
  });
  if (data) {
    window.location.assign(data.authorize_url);
    return "";
  }
  return errorText(error, "Couldn't start linking");
}

export async function completeSignIn(totpCode: string | null) {
  return api.POST("/auth/oauth/complete", { body: { totp_code: totpCode }, headers: CSRF });
}

/** The API sends the browser back with ?error=<code>; services/oauth.py. */
export function oauthErrorText(code: string, provider?: string | null): string {
  const name = PROVIDER_NAMES[provider as ProviderId] ?? "the provider";
  switch (code) {
    case "state":
      return "That sign-in expired or was started in another browser. Try again.";
    case "denied":
      return `Signing in with ${name} was cancelled.`;
    case "provider":
      return `${name} didn't confirm who you are. Try again in a moment.`;
    case "email_unverified":
      return `Your ${name} account has no verified email address. Verify one with ${name}, then try again.`;
    case "account_unverified":
      return `An account with this email was started but never confirmed. If it's yours, reset its password from the sign-in page (that confirms the address), then continue with ${name} again.`;
    case "other_identity":
      return `The account with this email is linked to a different ${name} account.`;
    case "linked_elsewhere":
      return `That ${name} account is already linked to another Sentinel account.`;
    case "already_linked":
      return `Your account is already linked to a different ${name} account. Unlink it first.`;
    case "signup_closed":
      return "Sign-up is closed. Ask an organisation owner for an invitation.";
    case "disabled":
      return "This account is disabled.";
    case "rate_limited":
      return "Too many attempts. Try again later.";
    case "off":
      return "That sign-in provider isn't set up here.";
    default:
      return "Couldn't sign you in. Try again.";
  }
}
