"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

export default function Login() {
  const [pin, setPin] = useState("");
  const [err, setErr] = useState("");
  const [auto, setAuto] = useState(false);
  const router = useRouter();

  // Opened from the bot menu: initData → exchanged for a cookie, then signed in. Without this
  // the Mini App is stuck on the PIN form (the "/" document cannot carry headers).
  useEffect(() => {
    const initData = window.Telegram?.WebApp?.initData;
    if (!initData) return;
    setAuto(true);
    fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ initData }),
    })
      .then((r) => (r.ok ? router.replace("/") : setAuto(false)))
      .catch(() => setAuto(false));
  }, [router]);

  return (
    <div className="flex min-h-dvh items-center justify-center">
      <form
        className="w-80 rounded-xl border border-line bg-panel p-6"
        onSubmit={async (e) => {
          e.preventDefault();
          setErr("");
          const r = await fetch("/api/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pin }),
          });
          if (r.ok) router.push("/");
          else setErr("Wrong PIN");
        }}
      >
        <h1 className="mb-4 text-lg font-extrabold">🌵 Airdrop Tracker</h1>
        {auto ? (
          <p className="text-sm text-muted">Signing in via Telegram…</p>
        ) : (
          <>
        <input
          type="password"
          value={pin}
          onChange={(e) => setPin(e.target.value)}
          placeholder="PIN"
          className="w-full rounded-lg border border-line bg-panel2 px-3 py-2 outline-none focus:border-signal/60"
          autoFocus
        />
        {err && <p className="mt-2 text-sm text-alert">{err}</p>}
        <button className="mt-4 w-full rounded-lg bg-signal py-2 font-semibold text-base active:scale-95">
          Sign in
        </button>
          </>
        )}
      </form>
    </div>
  );
}
