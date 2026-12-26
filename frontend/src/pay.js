import { api } from "./api";

/*
 * Creates the payment order and opens checkout. The server checks everything
 * again first, and asking twice for the same purchase returns the same order.
 */
export async function pay(transactionId, nameOf) {
  const body = { transaction_id: transactionId };
  const order = await api("/transactions/execute", body);
  if (order.state !== "EXECUTING") {
    return { state: order.state, reasons: order.reasons || [order.message] };
  }

  const checkout =
    order.provider === "simulated"
      ? await api("/simulated/checkout", body)
      : await openRazorpay(order, nameOf);

  const verified = await api("/transactions/verify-payment", {
    transaction_id: transactionId,
    razorpay_payment_id: checkout.razorpay_payment_id,
    razorpay_order_id: checkout.razorpay_order_id,
    razorpay_signature: checkout.razorpay_signature,
  });
  return { state: verified.state, reasons: ["The payment signature was verified."] };
}

async function openRazorpay(order, nameOf) {
  if (!window.Razorpay) {
    throw new Error("Razorpay Checkout did not load. Refresh the page.");
  }
  const purchase = await api(`/transactions/${order.transaction_id}`);

  return new Promise((resolve, reject) => {
    const window_ = new window.Razorpay({
      key: import.meta.env.VITE_RAZORPAY_KEY_ID,
      amount: order.amount,
      currency: order.currency,
      name: "AgentGuard",
      description: nameOf(purchase.proposal.product_id),
      order_id: order.order_id,
      handler: resolve,
      // Closing is not failing. A payment in progress can still arrive later.
      modal: {
        ondismiss: () =>
          reject(new Error("Checkout was closed. You can finish it under Purchases.")),
      },
    });
    window_.open();
  });
}
