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

/** Wrap fetch SEKALI di module scope — berlaku di browser & Mini App:
 *  1. sisipkan X-Telegram-Init-Data kalau app dibuka dari Telegram (baca saat
 *     call, bukan saat eval — SDK kadang telat sebentar, baca lazy selalu aman)
 *  2. response 401 = sesi mati / cookie nggak cocok → lempar ke /login.
 *     Tanpa ini dashboard nempel "loading…" selamanya: cookie login lama tanpa
 *     binding + header initData = 401 di setiap API, nol jalan pulih ke login.
 *     Pengecualian: /api/login (PIN salah = error form, bukan sesi mati) &
 *     /api/tg-user/login (401 = userbot belum login, state normal di Setelan). */
if (typeof window !== "undefined" && !window.__tgFetchWrapped) {
  window.__tgFetchWrapped = true;
  const origFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const headers = new Headers(init?.headers);
    const url =
      typeof input === "string" ? input : input instanceof URL ? input.href : (input as Request).url;
    const sameOrigin = url.startsWith("/") || url.startsWith(window.location.origin);
    // initData = kredensial: jangan pernah dikirim ke origin lain.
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

/** Integrasi Telegram WebApp SDK — nyala pas app dibuka dari dalam Telegram.
 *  Di browser biasa (window.Telegram nggak ada) = no-op, app jalan normal. */
export default function TelegramWebApp() {
  useEffect(() => {
    const tg = window.Telegram?.WebApp;
    if (!tg) return;
    tg.ready();
    tg.expand();
    // header nyatu sama bg app (dark acid) — biar nggak ada pita putih di Telegram
    tg.setHeaderColor("#0b0b0b");
    tg.setBackgroundColor("#0b0b0b");
    // swipe-down buat close Mini App dimatiin — app scroll vertikal, tabrakan gesture
    tg.disableVerticalSwipes?.();
  }, []);

  return null;
}
