// Small presentational pieces shared by every page (docs/05, "Components to build first").
// They take data as props and use only token-based classes from app/styles.css.
import type { ReactNode } from "react";

import { SITE_DISCLAIMER, SYNTHETIC_NOTE } from "@/lib/copy";
import type { Mark, Status } from "@/lib/status";
import { gateMarks } from "@/lib/status";
import { count, stat } from "@/lib/format";
import type { components } from "@/lib/api-schema";

type GateRow = components["schemas"]["GateRow"];
type Bar = components["schemas"]["Bar"];

export function TopBar({ crumbs, facts }: { crumbs: ReactNode[]; facts?: ReactNode }) {
  return (
    <header className="topbar">
      <nav aria-label="Breadcrumb">
        <ol className="crumbs">
          {crumbs.map((c, i) => (
            <li key={i} aria-current={i === crumbs.length - 1 ? "page" : undefined}>
              {c}
            </li>
          ))}
        </ol>
      </nav>
      {facts ? <div className="topbar-facts">{facts}</div> : null}
    </header>
  );
}

export function PageHead({
  title,
  badge,
  sub,
  lede,
}: {
  title: ReactNode;
  badge?: ReactNode;
  sub?: ReactNode;
  lede?: ReactNode;
}) {
  return (
    <div className="page-head">
      <div>
        <h1>
          {title}
          {badge}
        </h1>
        {sub ? <p className="sub">{sub}</p> : null}
      </div>
      {lede ? <p className="lede">{lede}</p> : null}
    </div>
  );
}

export interface MetricItem {
  label: string;
  value: ReactNode;
  note?: ReactNode;
  fail?: boolean;
}

export function Metrics({ items, label }: { items: MetricItem[]; label: string }) {
  return (
    <dl className="metrics" aria-label={label}>
      {items.map((m) => (
        <div className="metric" key={m.label}>
          <dt className="micro">{m.label}</dt>
          <dd className={m.fail ? "value fail" : "value"}>{m.value}</dd>
          {m.note ? <dd className="note">{m.note}</dd> : null}
        </div>
      ))}
    </dl>
  );
}

export function Panel({
  title,
  meta,
  children,
  foot,
  id,
}: {
  title: string;
  meta?: ReactNode;
  children: ReactNode;
  foot?: ReactNode;
  id?: string;
}) {
  const headingId = id ?? `panel-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`;
  return (
    <section className="panel" aria-labelledby={headingId}>
      <div className="panel-head">
        <h2 id={headingId}>{title}</h2>
        {meta ? <span className="meta">{meta}</span> : null}
      </div>
      {children}
      {foot ? <div className="panel-foot">{foot}</div> : null}
    </section>
  );
}

export function StatusMark({ status }: { status: Status }) {
  switch (status.shape) {
    case "fail":
      return <span className="badge fail">{status.label}</span>;
    case "plain":
      return <span className="badge plain">{status.label}</span>;
    case "pass":
      return <span className="state-pass">{status.label}</span>;
    case "reported":
      return <span className="state-reported">{status.label}</span>;
    case "none":
      return <span className="state-none">{status.label}</span>;
  }
}

export function SyntheticBadge({ synthetic }: { synthetic: boolean }) {
  if (!synthetic) return null;
  return (
    <span className="badge plain" title={SYNTHETIC_NOTE}>
      synthetic data
    </span>
  );
}

const MARK_WORDS: Record<Mark, string> = {
  pass: "passed",
  fail: "failed",
  error: "could not run",
  reported: "reported",
  none: "not run",
  blank: "not applicable",
};

export function GateBar({ gates }: { gates: GateRow[] }) {
  const marks = gateMarks(gates);
  const description = marks.map((m) => `${m.gate} ${MARK_WORDS[m.mark]}`).join(", ");
  return (
    <span className="gatebar" role="img" aria-label={`Gates: ${description}`}>
      {marks.map((m) => (
        <span key={m.gate} className={`g ${m.mark}`} title={`${m.gate}: ${MARK_WORDS[m.mark]}`} />
      ))}
    </span>
  );
}

export function GateLegend({ extra }: { extra?: ReactNode }) {
  return (
    <div className="legend">
      <span>
        <span className="gatebar" aria-hidden="true">
          <span className="g pass" />
        </span>
        passed
      </span>
      <span>
        <span className="gatebar" aria-hidden="true">
          <span className="g fail" />
        </span>
        failed
      </span>
      <span>
        <span className="gatebar" aria-hidden="true">
          <span className="g error" />
        </span>
        could not run
      </span>
      <span>
        <span className="gatebar" aria-hidden="true">
          <span className="g reported" />
        </span>
        reported, no pass mark
      </span>
      <span>
        <span className="gatebar" aria-hidden="true">
          <span className="g none" />
        </span>
        not run
      </span>
      {extra}
    </div>
  );
}

export function Footer() {
  return <p className="footer-note">{SITE_DISCLAIMER}</p>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

/** Gate 06's bar for the next trial: the Sharpe it would need, at N trials. */
export function BarValue({ bar }: { bar: Bar | null }) {
  if (!bar) return <span className="state-none">no Sharpe yet</span>;
  return (
    <>
      {bar.sharpe === null ? "out of reach" : stat(bar.sharpe)}
      <span className="secondary">at N = {count(bar.n_trials)}</span>
    </>
  );
}
