import { useState } from "react";

export function Card({ title, about, children, ...rest }) {
  return (
    <section className="card" {...rest}>
      <h2>{title}</h2>
      {about && <p className="quiet">{about}</p>}
      {children}
    </section>
  );
}

export function Table({ columns, children }) {
  return (
    <div className="table">
      <table>
        <thead>
          <tr>
            {columns.map((column) => (
              <th key={column} scope="col">
                {column}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function Pill({ tone, children }) {
  return <span className={`pill ${tone || ""}`}>{children}</span>;
}

/* A button for one server action, with its own error next to it. */
export function Action({ onRun, confirm, children, ...rest }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const run = async () => {
    if (confirm && !window.confirm(confirm)) {
      return;
    }
    setBusy(true);
    setError("");
    try {
      await onRun();
    } catch (problem) {
      setError(problem.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <button className="secondary" onClick={run} disabled={busy} {...rest}>
        {busy ? "Working…" : children}
      </button>
      {error && (
        <span className="error" role="alert">
          {error}
        </span>
      )}
    </>
  );
}
