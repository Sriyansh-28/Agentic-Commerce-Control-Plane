import { Action, Card, Pill, Table } from "./Card";
import { rupees, when } from "./format";

const STATES = {
  AUTHORIZED: ["Approved, not paid", ""],
  EXECUTING: ["Waiting for payment", ""],
  PAYMENT_UNKNOWN: ["Checking with the provider", ""],
  PAYMENT_VERIFIED: ["Paid", "good"],
  CAPTURED: ["Paid and captured", "good"],
  BLOCKED: ["Blocked", "bad"],
  FAILED: ["Failed", "bad"],
  REVIEW: ["Needs your review", "bad"],
};

export default function Purchases({ purchases, nameOf, payFor }) {
  if (purchases.length === 0) {
    return null;
  }
  return (
    <Card title="Purchases" about="The newest 100, from you and your agents.">
      <Table columns={["Product", "Amount", "Status", "Updated", ""]}>
        {purchases.map(({ transaction_id: id, proposal, state, ...rest }) => {
          const [label, tone] = STATES[state] || [state, ""];
          return (
            <tr key={id}>
              <th scope="row">{nameOf(proposal.product_id)}</th>
              <td>{rupees(proposal.amount)}</td>
              <td>
                <Pill tone={tone}>{label}</Pill>
              </td>
              <td>{when(rest.updated_at)}</td>
              <td className="buttons">
                {(state === "AUTHORIZED" || state === "EXECUTING") && (
                  <Action onRun={() => payFor(id)}>
                    {state === "AUTHORIZED" ? "Pay" : "Finish payment"}
                  </Action>
                )}
              </td>
            </tr>
          );
        })}
      </Table>
    </Card>
  );
}
