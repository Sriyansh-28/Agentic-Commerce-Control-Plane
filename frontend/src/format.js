const whole = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 0,
});
const exact = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" });

export const rupees = (amount) =>
  (Number.isInteger(amount) ? whole : exact).format(amount);

export const when = (time) =>
  new Date(time).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });

export const newId = (prefix) => `${prefix}_${crypto.randomUUID().slice(0, 8)}`;
