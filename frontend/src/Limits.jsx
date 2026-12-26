import { Action, Card, Pill, Table } from "./Card";
import { Field, Form, MoneyField } from "./Form";
import { rupees, when } from "./format";
import { statusOf } from "./status";

export default function Limits({ limits, products, now, act, onHistory }) {
  const add = ({ agent, product, most, total, days }) =>
    act("/admin/authorities", {
      agent_id: agent.trim(),
      product_id: product,
      max_amount: Number(most),
      ...(total && { total_limit: Number(total) }),
      valid_minutes: Number(days) * 24 * 60,
    });

  return (
    <Card
      title="Spending limits"
      about="Each limit lets one agent buy one product, up to an amount you choose."
    >
      {limits.length > 0 && (
        <Table
          columns={["Agent", "Product", "Per purchase", "Spent", "Ends", "Status", ""]}
        >
          {limits.map((limit) => {
            const status = statusOf(limit, now);
            return (
              <tr key={limit.authority_id}>
                <th scope="row">{limit.agent_id}</th>
                <td>{limit.product_name}</td>
                <td>{rupees(limit.max_amount)}</td>
                <td>
                  {rupees(limit.spent)} of {rupees(limit.total_limit)}
                </td>
                <td>{when(limit.expires_at)}</td>
                <td>
                  <Pill tone={status === "Active" ? "good" : ""}>{status}</Pill>
                </td>
                <td className="buttons">
                  <button
                    className="secondary"
                    onClick={() => {
                      onHistory(limit.authority_id);
                      document
                        .getElementById("history")
                        ?.scrollIntoView({ behavior: "smooth" });
                    }}
                  >
                    History
                  </button>
                  {status === "Active" && (
                    <Action
                      confirm={`Stop ${limit.agent_id} from buying ${limit.product_name}? This cannot be undone, but you can add a new limit.`}
                      onRun={() => act(`/admin/authorities/${limit.authority_id}/revoke`)}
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
      {products.length === 0 ? (
        <p>Add a product first.</p>
      ) : (
        <details open={limits.length === 0}>
          <summary>Add a limit</summary>
          <Form button="Add limit" onSend={add}>
            <Field label="Agent" name="agent" defaultValue="my-agent" maxLength="100" required />
            <Field label="Product">
              {/* No default: a limit must never land on a product by accident. */}
              <select name="product" defaultValue="" required>
                <option value="" disabled>
                  Choose a product
                </option>
                {products.map((product) => (
                  <option key={product.product_id} value={product.product_id}>
                    {product.name} ({rupees(product.price)})
                  </option>
                ))}
              </select>
            </Field>
            <MoneyField label="Most per purchase (₹)" name="most" required />
            <MoneyField
              label="Most in total (₹)"
              name="total"
              max="9999999999"
              hint="Empty means one full-price purchase."
            />
            <Field
              label="Days it lasts"
              name="days"
              type="number"
              min="1"
              max="30"
              defaultValue="7"
              required
            />
          </Form>
        </details>
      )}
    </Card>
  );
}
