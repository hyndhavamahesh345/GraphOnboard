import type { Metadata } from "next";
import { Analytics } from "@vercel/analytics/next";
import "./globals.css";

export const metadata: Metadata = {
  title: "GraphOnboard - Graphify-Powered AI Codebase Onboarding Assistant",
  description: "Understand, navigate, and onboard onto any codebase with Graphify code intelligence and graph-aware AI",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <body className="antialiased bg-zinc-950 text-white">
        {children}
        <Analytics />
      </body>
    </html>
  );
}
