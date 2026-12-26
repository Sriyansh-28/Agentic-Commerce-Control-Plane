import { useCallback, useEffect, useState } from "react";
import "./App.css";
import AuditTrail from "./AuditTrail";
import Buy from "./Buy";
import { Field, Form } from "./Form";
import Keys from "./Keys";
import Limits from "./Limits";
import Products from "./Products";
import Purchases from "./Purchases";
import { SignedOut, api, hasKey, signIn, signOut } from "./api";
import { pay } from "./pay";

export default function App() {
  const [me, setMe] = useState(null);
  const [checking, setChecking] = useState(hasKey);
  const [problem, setProblem] = useState("");

  useEffect(() => {
    if (!hasKey()) {
      return;
    }
    api("/me")
      .then(setMe, (error) => {
        if (error instanceof SignedOut) {
          signOut();
        }
        setProblem(error.message);
      })
      .finally(() => setChecking(false));
  }, []);

  const leave = useCallback((message = "") => {
    signOut();
    setProblem(message);
    setMe(null);
  }, []);

  return (
    <>
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">AG</span>
          <span>AgentGuard</span>
        </div>
        {me && (
          <button className="secondary" onClick={() => leave()}>
            Sign out
          </button>
        )}
      </header>
      <main>
        {me ? (
          <Dashboard me={me} onSignedOut={leave} />
        ) : checking ? (
          <p role="status">Signing in…</p>
        ) : (
          <SignIn problem={problem} onDone={setMe} />
        )}
      </main>
    </>
  );
}

function SignIn({ problem, onDone }) {
  return (
    <section className="card sign-in">
      <h1>Let an AI agent buy, within limits you set.</h1>
      <p>
        The agent can only propose. Fixed rules check your limit, the price and the
        stock again right before any payment.
      </p>
      {problem && (
        <p className="error" role="alert">
          {problem}
        </p>
      )}
      <Form button="Sign in" onSend={async ({ key }) => onDone(await signIn(key))}>
        <Field
          label="Owner key"
          name="key"
          type="password"
          autoComplete="current-password"
          required
        />
      </Form>
      <p className="quiet">
        This app is private to its owner.{" "}
        <a href="https://github.com/Sriyansh-28/Agentic-Commerce-Control-Plane">
          See how it works, or run your own
        </a>
        .
      </p>
    </section>
  );
}

function Dashboard({ me, onSignedOut }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [historyOf, setHistoryOf] = useState(null);
  const [version, setVersion] = useState(0);

  const refresh = useCallback(async () => {
    try {
      const [products, limits, purchases, keys] = await Promise.all([
        api("/admin/products"),
        api("/admin/authorities"),
        api("/admin/transactions"),
        api("/admin/keys"),
      ]);
      setData({ products, limits, purchases, keys, at: Date.now() });
      setVersion((count) => count + 1);
      setError("");
    } catch (problem) {
      if (problem instanceof SignedOut) {
        onSignedOut(problem.message);
      } else {
        setError(problem.message);
      }
    }
  }, [onSignedOut]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- loads once
    refresh();
  }, [refresh]);

  /* Runs an action, then reloads so the screen shows what the server has. */
  const act = async (path, body) => {
    try {
      return await api(path, body, "POST");
    } finally {
      await refresh();
    }
  };

  if (!data) {
    return error ? (
      <p className="error" role="alert">
        {error} <button onClick={refresh}>Try again</button>
      </p>
    ) : (
      <p role="status">Loading…</p>
    );
  }

  const nameOf = (id) =>
    data.products.find((product) => product.product_id === id)?.name || id;
  const payFor = async (id) => {
    try {
      return await pay(id, nameOf);
    } finally {
      await refresh();
    }
  };
  const history = historyOf || data.limits[0]?.authority_id;

  return (
    <>
      {me.payment_provider === "simulated" && (
        <p className="notice">Payments are simulated. No money moves.</p>
      )}
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <Products products={data.products} act={act} />
      <Limits
        limits={data.limits}
        products={data.products}
        now={data.at}
        act={act}
        onHistory={setHistoryOf}
      />
      <Buy limits={data.limits} now={data.at} act={act} payFor={payFor} />
      <Purchases purchases={data.purchases} nameOf={nameOf} payFor={payFor} />
      <Keys keys={data.keys} limits={data.limits} now={data.at} act={act} />
      {history && (
        <AuditTrail
          authorityId={history}
          limits={data.limits}
          onChoose={setHistoryOf}
          version={version}
        />
      )}
    </>
  );
}
