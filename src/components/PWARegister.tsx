"use client";
import { useEffect } from "react";

// Register the SW once (PWA install-able). Fails silently — PWA is not a core feature.
export default function PWARegister() {
  useEffect(() => {
    const t = setTimeout(() => void navigator.serviceWorker.register("/sw.js").catch(() => {}), 1500);
    return () => clearTimeout(t);
  }, []);
  return null;
}
