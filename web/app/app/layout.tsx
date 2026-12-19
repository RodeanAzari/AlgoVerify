import Link from "next/link";
import type { ReactNode } from "react";

import { Nav, type NavItem } from "@/components/Nav";
import { api } from "@/lib/api";

// Every page reads the ledger as it is now; nothing is prerendered or cached.
export const dynamic = "force-dynamic";

export default async function AppLayout({ children }: { children: ReactNode }) {
  const strategies = await api.strategies();
  const trials = strategies.reduce((sum, s) => sum + s.trials, 0);
  const items: NavItem[] = [
    { label: "Overview", href: "/app", exact: true },
    { label: "Strategies", href: "/app/strategies", count: strategies.length },
    { label: "Research", href: "/app/research" },
    { label: "Optimiser", href: "/app/optimiser" },
    { label: "Research ledger", href: "/app/ledger", count: trials },
    { label: "Portfolio", href: "/app/portfolio" },
    { label: "Paper trading", href: "/app/paper" },
    { label: "Settings", href: null, note: "later" },
  ];
  const brand = (
    <Link href="/app" className="brand">
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 18 18">
        <rect x="1" y="1" width="4" height="16" />
        <rect x="7" y="6" width="4" height="11" />
        <rect className="hollow" x="13.75" y="1.75" width="2.5" height="14.5" strokeWidth="1.5" />
      </svg>
      AlgoVerify
    </Link>
  );
  return (
    <div className="shell">
      <aside className="sidebar">
        <Nav items={items} brand={brand} />
        <div className="sidebar-foot">
          <p className="white">Local build</p>
          <p className="t3">owner only, read-only</p>
        </div>
      </aside>
      <div className="main">{children}</div>
    </div>
  );
}
