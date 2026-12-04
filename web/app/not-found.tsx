import Link from "next/link";

export default function NotFoundPage() {
  return (
    <main className="page">
      <div className="panel">
        <div className="empty">
          <p className="white">Nothing here.</p>
          <p>
            No strategy, run or sweep with that id in this workspace.{" "}
            <Link href="/app/strategies">Back to strategies</Link>
          </p>
        </div>
      </div>
    </main>
  );
}
