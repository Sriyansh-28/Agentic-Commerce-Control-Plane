import { useEffect, useState } from "react";
import { Card, Pill } from "./Card";
import { Field } from "./Form";
import { api } from "./api";
import { when } from "./format";

const LABELS = {
  AUTHORITY_CREATED: "Limit created",
  AUTHORITY_REVOKED: "Limit revoked",
  PROPOSAL_AUTHORIZED: "Purchase approved",
  PROPOSAL_BLOCKED: "Purchase blocked",
  EXECUTION_STARTED: "Budget and stock held",
  EXECUTION_BLOCKED: "Payment blocked",
  ORDER_CREATED: "Payment order created",
  ORDER_AMOUNT_MISMATCH: "Order amount did not match",
  CHECKOUT_VERIFIED: "Payment signature verified",
  CHECKOUT_SIGNATURE_REJECTED: "Forged payment refused",
  PAYMENT_CAPTURED: "Payment captured",
  PAYMENT_ATTEMPT_FAILED: "Payment attempt failed",
  PAYMENT_FAILED: "Payment failed",
  PAYMENT_OUTCOME_UNKNOWN: "No clear answer from the provider",
  CAPTURE_MISMATCH: "Captured amount did not match",
  EXTRA_CAPTURE: "Extra payment captured",
};

/* The hash-chained log of one limit. `version` changes after every action. */
export default function AuditTrail({ authorityId, limits, onChoose, version }) {
  const [loaded, setLoaded] = useState(null);

  useEffect(() => {
    let current = true;
    api(`/audit/authorities/${authorityId}`).then(
      (trail) => current && setLoaded({ authorityId, trail }),
      () => current && setLoaded({ authorityId, failed: true })
    );
    return () => {
      current = false;
    };
  }, [authorityId, version]);

  // Never show one limit's events under another limit's name.
  const { trail, failed } = loaded?.authorityId === authorityId ? loaded : {};

  return (
    <Card
      id="history"
      title="History"
      about="Every step is linked to the one before it, so an edited record shows up."
    >
      <Field label="Limit">
        <select value={authorityId} onChange={(event) => onChoose(event.target.value)}>
          {limits.map((limit) => (
            <option key={limit.authority_id} value={limit.authority_id}>
              {limit.agent_id}: {limit.product_name}, {when(limit.expires_at)}
            </option>
          ))}
        </select>
      </Field>
      {failed && <p className="error">The history could not be loaded.</p>}
      {trail && (
        <>
          <p>
            <Pill tone={trail.integrity.valid ? "good" : "bad"}>
              {trail.integrity.valid ? "Nothing altered" : "Records were altered"}
            </Pill>
          </p>
          <ol className="events">
            {trail.events.map((event) => (
              <li key={event.seq}>
                <strong>{LABELS[event.event_type] || event.event_type}</strong>
                <time dateTime={event.occurred_at}>{when(event.occurred_at)}</time>
                <code title={event.hash}>{event.hash.slice(0, 12)}</code>
              </li>
            ))}
          </ol>
        </>
      )}
    </Card>
  );
}
