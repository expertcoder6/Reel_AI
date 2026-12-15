import type { Metadata } from "next";
import Link from "next/link";
import { Clapperboard } from "lucide-react";
import type { ReactNode } from "react";
import { AppProviders } from "@/components/layout/providers";
import "./globals.css";

export const metadata: Metadata = { title: "Reel AI", description: "Turn an idea into a video" };

export default function RootLayout({ children }: { children: ReactNode }) {
  const links = [["/", "Dashboard"], ["/projects/new", "Create"], ["/providers", "Providers"], ["/settings", "Settings"]];
  return (
    <html lang="en">
      <body>
        <header className="border-b border-slate-200 bg-white">
          <nav className="mx-auto flex max-w-5xl flex-wrap items-center gap-4 px-4 py-3 text-sm">
            <Link href="/" className="mr-auto flex items-center gap-2 text-lg font-bold">
              <Clapperboard className="text-brand" aria-hidden /> Reel AI
            </Link>
            {links.map(([href, text]) => (
              <Link key={href} href={href} className="text-slate-600 hover:text-brand">{text}</Link>
            ))}
          </nav>
        </header>
        <main className="mx-auto max-w-5xl space-y-6 px-4 py-6">
          <AppProviders>{children}</AppProviders>
        </main>
      </body>
    </html>
  );
}
