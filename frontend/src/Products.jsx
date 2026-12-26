import { useState } from "react";
import { Action, Card, Table } from "./Card";
import { Field, Form, MoneyField } from "./Form";
import { newId, rupees } from "./format";

export default function Products({ products, act }) {
  const add = ({ name, category, price, inventory, sizes, shop }) =>
    act("/admin/products", {
      product_id: newId("prod"),
      merchant_id: shop.trim(),
      name: name.trim(),
      category: category.trim(),
      price: Number(price),
      inventory: Number(inventory),
      available_sizes: (sizes.match(/\d+/g) || []).map(Number),
    });

  return (
    <Card title="Products" about="What agents may buy, at your price.">
      {products.length > 0 && (
        <Table columns={["Product", "Category", "Shop", "Price", "Stock"]}>
          {products.map((product) => (
            <tr key={product.product_id}>
              <th scope="row">{product.name}</th>
              <td>{product.category}</td>
              <td>{product.merchant_id}</td>
              <td>
                <Edit
                  label={`Price of ${product.name}`}
                  shown={rupees(product.price)}
                  value={product.price}
                  input={{ min: 1, max: 10000000, step: 0.01 }}
                  onSave={(price) =>
                    act(`/merchant/products/${product.product_id}/price`, { price })
                  }
                />
              </td>
              <td>
                <Edit
                  label={`Stock of ${product.name}`}
                  shown={product.inventory}
                  value={product.inventory}
                  input={{ min: 0, max: 2147483647, step: 1 }}
                  onSave={(inventory) =>
                    act(`/merchant/products/${product.product_id}/stock`, { inventory })
                  }
                />
              </td>
            </tr>
          ))}
        </Table>
      )}
      <details open={products.length === 0}>
        <summary>Add a product</summary>
        <Form button="Add product" onSend={add}>
          <Field label="Name" name="name" maxLength="100" required />
          <Field label="Category" name="category" maxLength="100" required />
          <MoneyField label="Price (₹)" name="price" required />
          <Field
            label="In stock"
            name="inventory"
            type="number"
            min="0"
            max="2147483647"
            defaultValue="1"
            required
          />
          <Field label="Sizes, if any" name="sizes" placeholder="8, 9, 10" />
          <Field label="Shop" name="shop" defaultValue="my-shop" maxLength="100" required />
        </Form>
      </details>
    </Card>
  );
}

function Edit({ label, shown, value, input, onSave }) {
  const [draft, setDraft] = useState(null);

  if (draft === null) {
    return (
      <button
        className="edit"
        onClick={() => setDraft(String(value))}
        aria-label={`${label}: ${shown}. Change`}
      >
        {shown}
      </button>
    );
  }
  return (
    <span className="editing">
      <input
        type="number"
        aria-label={label}
        value={draft}
        onChange={(event) => setDraft(event.target.value)}
        autoFocus
        {...input}
      />
      <Action
        disabled={draft === ""}
        onRun={async () => {
          await onSave(Number(draft));
          setDraft(null);
        }}
      >
        Save
      </Action>
      <button className="secondary" onClick={() => setDraft(null)}>
        Cancel
      </button>
    </span>
  );
}
