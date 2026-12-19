"use client";

// The Track A sidebar (docs/05): the same items on every page. Client side only for the
// phone drawer's toggle and the current-page mark. Items for later phases are shown but
// are not links.
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState } from "react";

export interface NavItem {
  label: string;
  href: string | null; // null: a later phase, shown but not built
  count?: number;
  note?: string;
  exact?: boolean; // current only on this very path, not on the pages under it
}

export function Nav({ items, brand }: { items: NavItem[]; brand: React.ReactNode }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  return (
    <>
      <div className="brand-row">
        {brand}
        <button
          type="button"
          className="menu-button"
          aria-expanded={open}
          aria-controls="app-nav"
          onClick={() => setOpen(!open)}
        >
          Menu
        </button>
      </div>
      <nav id="app-nav" className="nav" aria-label="App" data-open={open}>
        <ul className="nav-list">
          {items.map((item) => (
            <li key={item.label}>
              {item.href ? (
                <Link
                  className="nav-item"
                  href={item.href}
                  aria-current={
                    (item.exact ? pathname === item.href : pathname.startsWith(item.href))
                      ? "page"
                      : undefined
                  }
                  onClick={() => setOpen(false)}
                >
                  <span>{item.label}</span>
                  {item.count !== undefined ? (
                    <span className="nav-count">{item.count}</span>
                  ) : null}
                </Link>
              ) : (
                <span className="nav-item later">
                  <span>{item.label}</span>
                  <span className="nav-count">{item.note}</span>
                </span>
              )}
            </li>
          ))}
        </ul>
      </nav>
    </>
  );
}
