"use client";

// Shown when the viewer API cannot be read. The message never echoes server detail: an
// error could carry strategy content (CLAUDE.md rule 9).
export default function ViewerError({ reset }: { error: Error; reset: () => void }) {
  return (
    <main className="page">
      <div className="panel">
        <div className="empty">
          <p className="white">The viewer could not read the ledger.</p>
          <p>
            Check that the API is running with <code>make api</code>, then try again.
          </p>
          <button type="button" className="button" onClick={reset}>
            Try again
          </button>
        </div>
      </div>
    </main>
  );
}
