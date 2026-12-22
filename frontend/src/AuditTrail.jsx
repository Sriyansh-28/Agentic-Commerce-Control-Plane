import { useEffect, useState } from "react";
import { api } from "./api";

const LABELS = {
  AUTHORITY_CREATED: "Authority created",
  PROPOSAL_AUTHORIZED: "Proposal authorized",
  PROPOSAL_BLOCKED: "Proposal blocked",
  EXECUTION_STARTED: "Budget and stock held",
  EXECUTION_BLOCKED: "Payment blocked",
  ORDER_CREATED: "Payment order created",
  CHECKOUT_VERIFIED: "Checkout signature verified",
  CHECKOUT_SIGNATURE_REJECTED: "Forged checkout refused",
  PAYMENT_CAPTURED: "Payment captured",
  PAYMENT_FAILED: "Payment failed",
};

/* Live view of the hash-chained log. `version` changes after every action. */
export default function AuditTrail({ authorityId, version }) {
  const [trail, setTrail] = useState(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let current = true;

    api(`/audit/authorities/${authorityId}`, { method: "GET" })
      .then((data) => {
        if (current) {
          setTrail(data);
          setFailed(false);
        }
      })
      .catch(() => current && setFailed(true));

    return () => {
      current = false;
    };
  }, [authorityId, version]);

  return (
    <section className="card audit-card">
      <div className="card-header">
        <div>
          <span className="card-label">AUDIT TRAIL</span>
          <h2>What AgentGuard recorded</h2>
        </div>

        {trail && !failed && (
          <span className="status-pill">
            {trail.integrity.valid ? "CHAIN INTACT" : "TAMPERED"}
          </span>
        )}
      </div>

      {failed && <p>The audit trail could not be loaded.</p>}

      <ol className="audit-list">
        {trail?.events.map((event) => (
          <li key={event.seq}>
            <strong>{LABELS[event.event_type] || event.event_type}</strong>
            <time dateTime={event.occurred_at}>
              {new Date(event.occurred_at).toLocaleTimeString()}
            </time>
            <code title={event.hash}>{event.hash.slice(0, 12)}</code>
          </li>
        ))}
      </ol>
    </section>
  );
}
