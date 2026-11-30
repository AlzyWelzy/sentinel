import type { Metadata, Viewport } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";

import { themeScript } from "@/components/theme";
import { Providers } from "@/lib/session";

import "./globals.css";

const body = Inter({ subsets: ["latin"], variable: "--font-body" });
const data = JetBrains_Mono({ subsets: ["latin"], variable: "--font-data" });

export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#fafafa" },
    { media: "(prefers-color-scheme: dark)", color: "#0a0a0b" },
  ],
};

export const metadata: Metadata = {
  title: { default: "Sentinel", template: "%s · Sentinel" },
  icons: { icon: "/icons/icon-192.png", apple: "/icons/apple-touch-icon.png" },
  appleWebApp: { capable: true, title: "Sentinel", statusBarStyle: "black-translucent" },
  description:
    "Server and uptime monitoring with alerts that say exactly what failed. Metrics, logs, uptime checks and status pages.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning className={`${body.variable} ${data.variable}`}>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
      </head>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
