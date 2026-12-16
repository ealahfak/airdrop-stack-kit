import type { Metadata, Viewport } from "next";
import Script from "next/script";
import { Nunito, JetBrains_Mono } from "next/font/google";
import PWARegister from "@/components/PWARegister";
import TelegramWebApp from "@/components/TelegramWebApp";
import "./globals.css";

const nunito = Nunito({ subsets: ["latin"], variable: "--font-nunito" });
const jbMono = JetBrains_Mono({ subsets: ["latin"], variable: "--font-jetbrains" });

export const metadata: Metadata = {
  title: "Airdrop Tracker",
  description: "Screener airdrop, papan kartu, validasi, dan eksekutor quest.",
  manifest: "/manifest.webmanifest",
};

export const viewport: Viewport = {
  themeColor: "#0b0b0b",
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="id">
      <body className={`${nunito.variable} ${jbMono.variable} min-h-dvh bg-base text-ink antialiased`}>
        {/* SDK Telegram: tanpa ini window.Telegram nggak pernah ada → Mini App
            jatuh ke /login walau initData server-side sudah benar. */}
        <Script src="https://telegram.org/js/telegram-web-app.js" strategy="beforeInteractive" />
        <PWARegister />
        <TelegramWebApp />
        {children}
      </body>
    </html>
  );
}
