"use client";

import { useEffect } from "react";

declare global {
  interface Window {
    Telegram?: {
      WebApp: {
        ready(): void;
        expand(): void;
        setHeaderColor(color: string): void;
        setBackgroundColor(color: string): void;
        disableVerticalSwipes?: () => void;
        initData?: string;
      };
    };
    __tgFetchWrapped?: boolean;
  }
}

/** Wrap fetch ONCE at module scope — works in the browser & Mini App:
 *  1. inject X-Telegram-Init-Data when the app is opened from Telegram (read at
 *     call time, not eval time — the SDK is sometimes a beat late, lazy read is always safe)
 *  2. a 401 response = dead session / cookie mismatch → push to /login.
 *     Without this the dashboard sticks on "loading…" forever: an old login cookie without
 *     binding + the initData header = a 401 on every API, no way back to login.
 *     Exceptions: /api/login (wrong PIN = form error, not a dead session) &
 *     /api/tg-user/login (401 = userbot not logged in, a normal state in Settings). */
if (typeof window !== "undefined" && !window.__tgFetchWrapped) {
  window.__tgFetchWrapped = true;
  const origFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const headers = new Headers(init?.headers);
    const url =
      typeof input === "string" ? input : input instanceof URL ? input.href : (input as Request).url;
    const sameOrigin = url.startsWith("/") || url.startsWith(window.location.origin);
    // initData = credentials: never send it to another origin.
    const initData = sameOrigin ? window.Telegram?.WebApp?.initData : undefined;
    if (initData) headers.set("X-Telegram-Init-Data", initData);
    const res = await origFetch(input, { ...init, headers });
    if (
      res.status === 401 &&
      sameOrigin &&
      !url.includes("/api/login") &&
      !url.includes("/api/tg-user/login") &&
      !window.location.pathname.startsWith("/login")
    ) {
      window.location.href = "/login";
    }
    return res;
  };
}

/** Telegram WebApp SDK integration — switches on when the app is opened from inside Telegram.
 *  In a normal browser (no window.Telegram) = no-op, the app runs normally. */
export default function TelegramWebApp() {
  useEffect(() => {
    const tg = window.Telegram?.WebApp;
    if (!tg) return;
    tg.ready();
    tg.expand();
    // the header matches the app bg (dark acid) — so there is no white band in Telegram
    tg.setHeaderColor("#0b0b0b");
    tg.setBackgroundColor("#0b0b0b");
    // swipe-down to close the Mini App is disabled — the app scrolls vertically, the gesture collides
    tg.disableVerticalSwipes?.();
  }, []);

  return null;
}
