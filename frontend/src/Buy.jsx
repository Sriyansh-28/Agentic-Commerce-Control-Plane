import { useState } from "react";
import { Action, Card, Pill } from "./Card";
import { Field, Form } from "./Form";
import { rupees } from "./format";
import { statusOf } from "./status";

export default function Buy({ limits, now, act, payFor }) {
  const active = limits.filter((limit) => statusOf(limit, now) === "Active");
  const [chosen, setChosen] = useState("");
  const [result, setResult] = useState(null);

  if (active.length === 0) {
    return null;
  }
  const limit = active.find((l) => l.authority_id === chosen) || active[0];

  const ask = async ({ request }) => {
    setResult(null);
    const reply = await act("/agent/purchase", {
      request,
      authority_id: limit.authority_id,
      product_ids: [limit.product_id],
    });
    setResult(reply);
  };

  return (
    <Card
      title="Ask for a purchase"
      about="Write it the way you would tell an agent. Nothing is paid until you press Pay."
    >
      <Form key={limit.authority_id} button="Ask" onSend={ask}>
        <Field label="Limit to use">
          <select
            value={limit.authority_id}
            onChange={(event) => {
              setChosen(event.target.value);
              setResult(null);
            }}
          >
            {active.map((l) => (
              <option key={l.authority_id} value={l.authority_id}>
                {l.agent_id}: {l.product_name}, up to {rupees(l.max_amount)}
              </option>
            ))}
          </select>
        </Field>
        <Field
          label="Request"
          name="request"
          maxLength="500"
          defaultValue={`Buy ${limit.product_name} under ${rupees(limit.max_amount)}`}
          required
        />
      </Form>
      {result && (
        <Result key={result.transaction_id} proposed={result} payFor={payFor} />
      )}
    </Card>
  );
}

function Result({ proposed, payFor }) {
  const [paid, setPaid] = useState(null);
  const { state, reasons } = paid || proposed;

  return (
    <div className="result" role="status">
      <p>
        <strong>
          {proposed.product.name}, {rupees(proposed.proposal.amount)}
        </strong>{" "}
        <Pill tone={state === "BLOCKED" ? "bad" : "good"}>
          {state.replaceAll("_", " ")}
        </Pill>
      </p>
      {reasons && (
        <ul>
          {reasons.map((reason) => (
            <li key={reason}>{reason}</li>
          ))}
        </ul>
      )}
      {state === "AUTHORIZED" && (
        <Action
          className="primary"
          onRun={async () => setPaid(await payFor(proposed.transaction_id))}
        >
          Pay {rupees(proposed.proposal.amount)}
        </Action>
      )}
    </div>
  );
}
