import { useState } from "react";
import { Action, Card, Pill, Table } from "./Card";
import { Field, Form } from "./Form";
import { rupees, when } from "./format";
import { statusOf } from "./status";

export default function Keys({ keys, limits, now, act }) {
  const [created, setCreated] = useState(null);
  const agents = [...new Set(limits.map((limit) => limit.agent_id))];
  const usable = limits.filter((limit) => statusOf(limit, now) === "Active");
  const shown = keys.filter((key) => key.roles.join() === "agent");

  const add = async ({ agent, days }) => {
    setCreated(null);
    const { api_key } = await act("/admin/keys", {
      name: `${agent} key`,
      roles: ["agent"],
      agent_id: agent,
      valid_days: Number(days),
    });
    setCreated({ agent, api_key });
  };

  if (agents.length === 0) {
    return null;
  }
  return (
    <Card
      title="Agent keys"
      about="Give one to an AI agent. It can buy within that agent's limits, and nothing else."
    >
      {shown.length > 0 && (
        <Table columns={["Agent", "Created", "Status", ""]}>
          {shown.map((key) => {
            const over = key.expires_at && new Date(key.expires_at).getTime() <= now;
            const status = key.revoked_at ? "Revoked" : over ? "Ended" : "Active";
            return (
              <tr key={key.key_id}>
                <th scope="row">{key.agent_id}</th>
                <td>{when(key.created_at)}</td>
                <td>
                  <Pill tone={status === "Active" ? "good" : ""}>{status}</Pill>
                </td>
                <td className="buttons">
                  {status === "Active" && (
                    <Action
                      confirm={`Revoke this key? ${key.agent_id} will be locked out at once.`}
                      onRun={() => act(`/admin/keys/${key.key_id}/revoke`)}
                    >
                      Revoke
                    </Action>
                  )}
                </td>
              </tr>
            );
          })}
        </Table>
      )}
      {usable.length > 0 && (
        <details>
          <summary>What to tell the agent</summary>
          <p className="quiet">
            Besides its key, an agent needs these IDs. They are not secret.
          </p>
          <Table columns={["Agent", "Product", "Per purchase", "Authority ID", "Product ID"]}>
            {usable.map((limit) => (
              <tr key={limit.authority_id}>
                <th scope="row">{limit.agent_id}</th>
                <td>{limit.product_name}</td>
                <td>{rupees(limit.max_amount)}</td>
                <td>
                  <code>{limit.authority_id}</code>
                </td>
                <td>
                  <code>{limit.product_id}</code>
                </td>
              </tr>
            ))}
          </Table>
        </details>
      )}
      <details>
        <summary>Create a key</summary>
        <Form button="Create key" onSend={add}>
          <Field label="Agent">
            <select name="agent" defaultValue="" required>
              <option value="" disabled>
                Choose an agent
              </option>
              {agents.map((agent) => (
                <option key={agent}>{agent}</option>
              ))}
            </select>
          </Field>
          <Field
            label="Days it works"
            name="days"
            type="number"
            min="1"
            max="365"
            defaultValue="30"
            required
          />
        </Form>
      </details>
      {created && (
        <div className="result" role="status">
          <p>
            Key for <strong>{created.agent}</strong>. Copy it now, because it is not
            shown again.
          </p>
          <code>{created.api_key}</code>
          <Action onRun={() => navigator.clipboard.writeText(created.api_key)}>Copy</Action>
          <button className="secondary" onClick={() => setCreated(null)}>
            Done
          </button>
        </div>
      )}
    </Card>
  );
}
