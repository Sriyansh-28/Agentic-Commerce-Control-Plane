import { useState } from "react";

export function Field({ label, hint, children, ...input }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children || <input {...input} />}
      {hint && <small>{hint}</small>}
    </label>
  );
}

/* Rupees and paise, within what the server accepts. */
export function MoneyField(props) {
  return (
    <Field type="number" min="1" max="10000000" step="0.01" inputMode="decimal" {...props} />
  );
}

/*
 * A form that sends its fields to `onSend`, shows what went wrong, and clears
 * itself when it worked.
 */
export function Form({ button, onSend, children }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (event) => {
    event.preventDefault();
    const form = event.currentTarget;
    setBusy(true);
    setError("");
    try {
      await onSend(Object.fromEntries(new FormData(form)));
      form.reset();
    } catch (problem) {
      setError(problem.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="form" onSubmit={submit}>
      <div className="fields">{children}</div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <button className="primary" disabled={busy}>
        {busy ? "Working…" : button}
      </button>
    </form>
  );
}
