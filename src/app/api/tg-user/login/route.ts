import { NextResponse } from "next/server";
import { TelegramClient } from "teleproto";
import { StringSession } from "teleproto/sessions";
import db from "@/lib/db";
import { userbotConfigured, saveSession, deleteSession } from "@/lib/tgUser";

// Login flow userbot (port v1): step1 {phone} → kode; step2 {phone, code} → (2FA?);
// step2b {phone, password} → done. In-memory pending state, single-user app.
interface PendingLogin {
  phone: string;
  client: TelegramClient;
  startPromise: Promise<void>;
  resolveCode?: (code: string) => void;
  resolvePassword?: (pw: string) => void;
  passwordSignal?: Promise<"password">;
  signalPassword?: () => void;
  lastError?: { errorMessage?: string; message?: string };
}
const pending = globalThis as unknown as { __hat_pending?: PendingLogin };

const API_ID = Number(process.env.TG_API_ID ?? 0);
const API_HASH = process.env.TG_API_HASH ?? "";

const AUTH_ERRORS: Record<string, string> = {
  PHONE_CODE_INVALID: "Wrong code. Send a new code.",
  PHONE_CODE_EXPIRED: "Code expired. Send a new code.",
  PHONE_NUMBER_INVALID: "Invalid phone number — international format, e.g. +628…",
  PHONE_NUMBER_BANNED: "This number is banned by Telegram.",
  SESSION_PASSWORD_NEEDED: "2FA password required.",
};

function teardown(p?: PendingLogin) {
  if (p && pending.__hat_pending === p) pending.__hat_pending = undefined;
  try {
    void p?.client.destroy();
  } catch {
    /* destroyed */
  }
}

function beginLogin(phone: string): PendingLogin {
  const client = new TelegramClient(new StringSession(""), API_ID, API_HASH, {
    connectionRetries: 3,
    requestRetries: 2,
  });
  const p: PendingLogin = { phone, client, startPromise: Promise.resolve() };
  p.passwordSignal = new Promise((resolve) => {
    p.signalPassword = () => resolve("password");
  });
  p.startPromise = client
    .start({
      phoneNumber: async () => phone,
      phoneCode: async () =>
        new Promise<string>((resolve) => {
          p.resolveCode = resolve;
        }),
      password: async () =>
        new Promise<string>((resolve) => {
          p.resolvePassword = resolve;
          p.signalPassword?.();
        }),
      onError: async (err: Error & { errorMessage?: string }) => {
        p.lastError = { errorMessage: err.errorMessage, message: err.message };
        return true;
      },
    })
    .then(() => undefined)
    .catch((err: Error & { errorMessage?: string }) => {
      p.lastError = { errorMessage: err.errorMessage, message: err.message };
    });
  pending.__hat_pending = p;
  return p;
}

function errText(p?: PendingLogin | null): string {
  const code = p?.lastError?.errorMessage;
  return (code && AUTH_ERRORS[code]) || p?.lastError?.message || "Login failed — request a new code.";
}

const withTimeout = <T,>(pr: Promise<T>, ms: number) =>
  Promise.race([pr, new Promise<never>((_, rej) => setTimeout(() => rej(new Error("timeout")), ms))]);

export async function POST(req: Request) {
  if (!userbotConfigured()) {
    return NextResponse.json({ error: "Set TG_API_ID/TG_API_HASH first (.env vault)" }, { status: 400 });
  }
  const body = (await req.json().catch(() => ({}))) as { phone?: string; code?: string; password?: string };
  const phone = (body.phone ?? "").trim();
  const code = (body.code ?? "").trim();
  const password = body.password ?? "";
  const p = pending.__hat_pending;
  try {
    if (password && p?.resolvePassword) {
      p.resolvePassword(password);
      await withTimeout(p.startPromise, 90000);
      if (p.lastError) {
        teardown(p);
        return NextResponse.json({ error: errText(p) }, { status: 400 });
      }
      saveSession(p.client);
      teardown(p);
      return NextResponse.json({ ok: true, step: "done" });
    }
    if (code && p && p.phone === phone && p.resolveCode) {
      p.resolveCode(code);
      const settled = await Promise.race([p.startPromise, p.passwordSignal, new Promise<never>((_, rej) => setTimeout(() => rej(new Error("timeout")), 90000))]);
      if (settled === "password") return NextResponse.json({ ok: true, step: "password_needed" });
      if (p.lastError) {
        teardown(p);
        return NextResponse.json({ error: errText(p) }, { status: 400 });
      }
      saveSession(p.client);
      teardown(p);
      return NextResponse.json({ ok: true, step: "done" });
    }
    if (!phone) return NextResponse.json({ error: "Phone number required" }, { status: 400 });
    if (p) teardown(p);
    const fresh = beginLogin(phone);
    await new Promise((resolve) => {
      const check = setInterval(() => {
        if (fresh.resolveCode || fresh.lastError) {
          clearInterval(check);
          resolve(null);
        }
      }, 100);
      setTimeout(() => {
        clearInterval(check);
        resolve(null);
      }, 20000);
    });
    if (fresh.lastError) {
      teardown(fresh);
      return NextResponse.json({ error: errText(fresh) }, { status: 400 });
    }
    return NextResponse.json({ ok: true, step: "code_sent" });
  } catch (e) {
    const msg = (e as Error).message === "timeout" ? "Timed out — try again" : ((e as Error).message ?? "login failed");
    teardown(pending.__hat_pending);
    return NextResponse.json({ error: msg }, { status: 400 });
  }
}

export async function GET() {
  const row = db.prepare("SELECT value FROM settings WHERE key = 'tg_user_session'").get() as { value: string } | undefined;
  return NextResponse.json({ configured: userbotConfigured(), loggedIn: Boolean(row?.value) });
}

export async function DELETE() {
  deleteSession();
  return NextResponse.json({ ok: true });
}
