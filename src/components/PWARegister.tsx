"use client";
import { useEffect } from "react";

// Register SW sekali (PWA install-able). Fail senyap — PWA bukan fitur inti.
export default function PWARegister() {
  useEffect(() => {
    const t = setTimeout(() => void navigator.serviceWorker.register("/sw.js").catch(() => {}), 1500);
    return () => clearTimeout(t);
  }, []);
  return null;
}
