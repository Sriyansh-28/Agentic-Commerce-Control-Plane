import logging
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import text
from sqlalchemy.exc import DataError
from starlette.concurrency import run_in_threadpool

from backend.auth.api_keys import (
    Principal,
    Role,
    create_key,
    list_keys,
    require,
    revoke_key,
)
from backend.config import get_settings
from backend.data import repository as repo
from backend.data.database import transaction
from backend.errors import AgentGuardError, Conflict, NotFound
from backend.guardrails.schemas import (
    ActionType,
    AuthorityEnvelope,
    Identifier,
    MerchantProduct,
    Price,
    Stock,
    Total,
    TransactionProposal,
)
from backend.ledger.audit_log import read_stream, record_event, verify_stream
from backend.observability import (
    DECISIONS,
    RequestContextMiddleware,
    configure_logging,
    request_id,
)
from backend.payments.provider import SimulatedProvider, get_provider
from backend.services import payments, purchases
from backend.services.rate_limit import hit

configure_logging()
logger = logging.getLogger("backend.api")
settings = get_settings()

app = FastAPI(
    title="AgentGuard",
    description="Runtime control plane for bounded AI commerce actions.",
    version="1.0.0",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type"],
)
app.add_middleware(RequestContextMiddleware)


def _error(status: int, code: str, detail: str | list) -> JSONResponse:
    return JSONResponse(
        {"detail": detail, "code": code, "request_id": request_id.get()},
        status_code=status,
        headers={"WWW-Authenticate": "Bearer"} if status == 401 else None,
    )


@app.exception_handler(AgentGuardError)
def handle_known_error(_: Request, exc: AgentGuardError) -> JSONResponse:
    return _error(exc.status_code, exc.code, exc.message)


@app.exception_handler(RequestValidationError)
def handle_invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
    # FastAPI's own reply repeats the input, and crashes if that is not Unicode.
    problems = [{k: e[k] for k in ("loc", "msg", "type")} for e in exc.errors()]
    return _error(422, "invalid_request", problems)


@app.exception_handler(DataError)
def handle_unstorable_value(_: Request, exc: DataError) -> JSONResponse:
    # For example a number too large for the column, or a NUL byte in text.
    return _error(400, "bad_request", "A value in the request is not valid.")


# --- Request bodies ---------------------------------------------------------


class AgentPurchaseRequest(BaseModel):
    request: str = Field(min_length=1, max_length=500)
    authority_id: Identifier
    product_ids: list[Identifier] = Field(min_length=1, max_length=50)


class ProposalRequest(BaseModel):
    proposal: TransactionProposal
    authority_id: Identifier


class TransactionRequest(BaseModel):
    transaction_id: Identifier


class PaymentVerificationRequest(BaseModel):
    transaction_id: Identifier
    razorpay_payment_id: str = Field(min_length=1, max_length=100)
    razorpay_order_id: str = Field(min_length=1, max_length=100)
    razorpay_signature: str = Field(min_length=1, max_length=200)


class PriceUpdateRequest(BaseModel):
    price: Price


class StockUpdateRequest(BaseModel):
    inventory: Stock


class AuthorityRequest(BaseModel):
    agent_id: Identifier
    product_id: Identifier
    max_amount: Price
    total_limit: Total | None = None
    valid_minutes: int = Field(default=1440, gt=0, le=60 * 24 * 30)

    @model_validator(mode="after")
    def total_covers_one_purchase(self) -> "AuthorityRequest":
        if self.total_limit is not None and self.total_limit < self.max_amount:
            raise ValueError("total_limit cannot be below max_amount.")
        return self


class KeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    roles: set[Role] = Field(min_length=1)
    agent_id: Identifier | None = None
    merchant_id: Identifier | None = None
    valid_days: int | None = Field(default=90, gt=0, le=365)

    @model_validator(mode="after")
    def scoped_roles_need_an_owner(self) -> "KeyRequest":
        if Role.AGENT in self.roles and not self.agent_id:
            raise ValueError("An agent key needs agent_id.")
        if Role.MERCHANT in self.roles and not self.merchant_id:
            raise ValueError("A merchant key needs merchant_id.")
        return self


# --- Health -----------------------------------------------------------------


@app.get("/")
def service_info():
    return {"service": "AgentGuard", "status": "running"}


@app.get("/readyz")
def ready():
    with transaction() as connection:
        connection.execute(text("SELECT 1 FROM transactions LIMIT 1"))
    return {"status": "ready"}


@app.get("/metrics")
def metrics(_: Principal = Depends(require(Role.AUDITOR))):
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/me")
def who_am_i(principal: Principal = Depends(require(*Role))):
    """What the calling key may do, and whether payments are real."""
    return {
        "key_id": principal.key_id,
        "roles": sorted(role.value for role in principal.roles),
        "agent_id": principal.agent_id,
        "merchant_id": principal.merchant_id,
        "payment_provider": settings.payment_provider,
    }


# --- Agent ------------------------------------------------------------------


@app.post("/agent/purchase")
def agent_purchase(
    body: AgentPurchaseRequest,
    principal: Principal = Depends(require(Role.AGENT)),
):
    """Turn a natural-language request into a guarded proposal. No payment."""
    with transaction() as connection:
        hit(
            connection,
            f"agent:{principal.key_id}",
            settings.agent_requests_per_minute,
            60,
        )
    result = purchases.propose_from_text(
        principal, body.request, body.authority_id, body.product_ids
    )
    DECISIONS.labels("proposal", result["decision"].value).inc()
    return result


@app.post("/transactions/evaluate")
def evaluate_transaction(
    body: ProposalRequest, principal: Principal = Depends(require(Role.AGENT))
):
    with transaction() as connection:
        result, price = purchases.evaluate(
            connection, principal, body.authority_id, body.proposal
        )
    return {
        "decision": result.decision,
        "reasons": result.reasons,
        "authority_id": body.authority_id,
        "product_id": body.proposal.product_id,
        "current_price": price,
    }


@app.post("/transactions/start")
def start_transaction(
    body: ProposalRequest, principal: Principal = Depends(require(Role.AGENT))
):
    with transaction() as connection:
        tx, result, price = purchases.start(
            connection, principal, body.authority_id, body.proposal
        )
    DECISIONS.labels("proposal", result.decision.value).inc()
    return {
        "transaction_id": tx.transaction_id,
        "state": tx.state,
        "decision": result.decision,
        "reasons": result.reasons,
        "authority_id": tx.authority_id,
        "authorized_price": tx.proposal.amount,
        "current_price": price,
        "currency": tx.proposal.currency,
    }


@app.post("/transactions/revalidate")
def revalidate_transaction(
    body: TransactionRequest, principal: Principal = Depends(require(Role.AGENT))
):
    """Re-run the policy check for a saved proposal. Changes nothing."""
    with transaction() as connection:
        tx = repo.get_transaction(connection, body.transaction_id)
        result, price = purchases.evaluate(
            connection, principal, tx.authority_id, tx.proposal
        )
    return {
        "transaction_id": tx.transaction_id,
        "state": tx.state,
        "decision": result.decision,
        "reasons": result.reasons,
        "authorized_price": tx.proposal.amount,
        "current_price": price,
        "currency": tx.proposal.currency,
    }


@app.get("/transactions/{transaction_id}")
def read_transaction(
    transaction_id: str, principal: Principal = Depends(require(Role.AGENT))
):
    with transaction() as connection:
        tx = repo.get_transaction(connection, transaction_id)
        authority = repo.get_authority(connection, tx.authority_id)
    principal.must_own_agent(authority.agent_id)
    return tx


# --- Payment ----------------------------------------------------------------


@app.post("/transactions/execute")
def execute_transaction(
    body: TransactionRequest, principal: Principal = Depends(require(Role.AGENT))
):
    """Final check, then create the payment order. Safe to retry."""
    result = payments.execute(principal, body.transaction_id, get_provider())
    blocked = result["state"] == "BLOCKED"
    DECISIONS.labels("execution", "BLOCK" if blocked else "ALLOW").inc()
    return result


@app.post("/transactions/verify-payment")
def verify_payment(
    body: PaymentVerificationRequest,
    principal: Principal = Depends(require(Role.AGENT)),
):
    tx = payments.verify_checkout(
        principal,
        body.transaction_id,
        body.razorpay_order_id,
        body.razorpay_payment_id,
        body.razorpay_signature,
        get_provider(),
    )
    return {
        "transaction_id": tx.transaction_id,
        "state": tx.state,
        "verified": True,
        "razorpay_order_id": tx.razorpay_order_id,
        "razorpay_payment_id": tx.razorpay_payment_id,
        "message": "Payment signature verified.",
    }


@app.post("/webhooks/razorpay")
async def razorpay_webhook(request: Request):
    """Authenticated by signature, not by API key."""
    secret = settings.razorpay_webhook_secret
    if secret is None:
        raise NotFound("Webhooks are not enabled.")
    signature = request.headers.get("X-Razorpay-Signature")
    event_id = request.headers.get("x-razorpay-event-id")
    if not signature or not event_id:
        raise AgentGuardError("Missing Razorpay signature or event ID header.")
    payload = await request.body()
    return await run_in_threadpool(
        payments.handle_webhook,
        event_id,
        payload,
        signature,
        secret.get_secret_value(),
    )


# --- Merchant ---------------------------------------------------------------


@app.post("/merchant/products/{product_id}/price")
def update_price(
    product_id: str,
    body: PriceUpdateRequest,
    principal: Principal = Depends(require(Role.MERCHANT)),
):
    with transaction() as connection:
        product = repo.get_product(connection, product_id, lock=True)
        principal.must_own_merchant(product.merchant_id)
        repo.set_price(connection, product_id, body.price)
        record_event(
            connection,
            stream=f"merchant:{product.merchant_id}",
            event_type="PRICE_CHANGED",
            actor=principal.key_id,
            details={
                "product_id": product_id,
                "old_price": product.price,
                "new_price": body.price,
            },
        )
    return {
        "product_id": product_id,
        "product_name": product.name,
        "old_price": product.price,
        "current_price": body.price,
        "currency": product.currency,
    }


@app.post("/merchant/products/{product_id}/stock")
def update_stock(
    product_id: str,
    body: StockUpdateRequest,
    principal: Principal = Depends(require(Role.MERCHANT)),
):
    """Set how many are left to sell. Units already held by orders are not in it."""
    with transaction() as connection:
        product = repo.get_product(connection, product_id, lock=True)
        principal.must_own_merchant(product.merchant_id)
        repo.set_inventory(connection, product_id, body.inventory)
        record_event(
            connection,
            stream=f"merchant:{product.merchant_id}",
            event_type="STOCK_CHANGED",
            actor=principal.key_id,
            details={
                "product_id": product_id,
                "old_inventory": product.inventory,
                "new_inventory": body.inventory,
            },
        )
    return {"product_id": product_id, "inventory": body.inventory}


# --- Admin ------------------------------------------------------------------


@app.get("/admin/keys")
def all_keys(_: Principal = Depends(require(Role.ADMIN))):
    with transaction() as connection:
        return list_keys(connection)


@app.get("/admin/products")
def all_products(_: Principal = Depends(require(Role.ADMIN))):
    with transaction() as connection:
        return repo.list_products(connection)


@app.get("/admin/authorities")
def all_authorities(_: Principal = Depends(require(Role.ADMIN))):
    with transaction() as connection:
        return repo.list_authorities(connection)


@app.get("/admin/transactions")
def all_transactions(_: Principal = Depends(require(Role.ADMIN))):
    with transaction() as connection:
        return repo.list_transactions(connection)


@app.post("/admin/keys", status_code=201)
def issue_key(body: KeyRequest, principal: Principal = Depends(require(Role.ADMIN))):
    expires_at = None
    if body.valid_days is not None:
        expires_at = datetime.now(UTC) + timedelta(days=body.valid_days)
    with transaction() as connection:
        key_id, api_key = create_key(
            connection,
            name=body.name,
            roles=body.roles,
            agent_id=body.agent_id,
            merchant_id=body.merchant_id,
            expires_at=expires_at,
        )
        record_event(
            connection,
            stream="admin",
            event_type="KEY_CREATED",
            actor=principal.key_id,
            details={"key_id": key_id, "roles": sorted(r.value for r in body.roles)},
        )
    return {"key_id": key_id, "api_key": api_key, "expires_at": expires_at}


@app.post("/admin/keys/{key_id}/revoke")
def revoke_api_key(key_id: str, principal: Principal = Depends(require(Role.ADMIN))):
    with transaction() as connection:
        revoke_key(connection, key_id)
        record_event(
            connection,
            stream="admin",
            event_type="KEY_REVOKED",
            actor=principal.key_id,
            details={"key_id": key_id},
        )
    return {"key_id": key_id, "revoked": True}


@app.post("/admin/products", status_code=201)
def create_product(
    body: MerchantProduct, principal: Principal = Depends(require(Role.ADMIN))
):
    with transaction() as connection:
        if repo.get_products(connection, [body.product_id]):
            raise Conflict("That product ID already exists.")
        repo.add_product(connection, body)
        record_event(
            connection,
            stream=f"merchant:{body.merchant_id}",
            event_type="PRODUCT_CREATED",
            actor=principal.key_id,
            details={"product_id": body.product_id, "price": body.price},
        )
    return body


@app.post("/admin/authorities", status_code=201)
def create_authority(
    body: AuthorityRequest, principal: Principal = Depends(require(Role.ADMIN))
):
    """Delegate spending power to an agent. Agents can never call this."""
    with transaction() as connection:
        product = repo.get_product(connection, body.product_id)
        authority = AuthorityEnvelope(
            authority_id=f"auth_{uuid.uuid4().hex}",
            agent_id=body.agent_id,
            allowed_action=ActionType.PURCHASE,
            merchant_id=product.merchant_id,
            product_id=product.product_id,
            max_amount=body.max_amount,
            total_limit=body.total_limit,
            currency=product.currency,
            expires_at=datetime.now(UTC) + timedelta(minutes=body.valid_minutes),
        )
        repo.add_authority(connection, authority)
        record_event(
            connection,
            stream=purchases.authority_stream(authority.authority_id),
            event_type="AUTHORITY_CREATED",
            actor=principal.key_id,
            details=authority.model_dump(mode="json"),
        )
    return authority


@app.post("/admin/authorities/{authority_id}/revoke")
def revoke_authority(
    authority_id: str, principal: Principal = Depends(require(Role.ADMIN))
):
    with transaction() as connection:
        repo.get_authority(connection, authority_id, lock=True)
        repo.revoke_authority(connection, authority_id)
        record_event(
            connection,
            stream=purchases.authority_stream(authority_id),
            event_type="AUTHORITY_REVOKED",
            actor=principal.key_id,
            details={},
        )
    return {"authority_id": authority_id, "revoked": True}


# --- Audit ------------------------------------------------------------------


@app.get("/audit/authorities/{authority_id}")
def read_audit(
    authority_id: str,
    expected_head: str | None = None,
    principal: Principal = Depends(require(Role.AGENT, Role.AUDITOR)),
):
    """The event history of one authority, plus a fresh integrity check."""
    stream = purchases.authority_stream(authority_id)
    with transaction() as connection:
        authority = repo.get_authority(connection, authority_id)
        if Role.AUDITOR not in principal.roles:
            principal.must_own_agent(authority.agent_id)
        integrity = verify_stream(connection, stream, expected_head)
        events = read_stream(connection, stream)
    return {"integrity": integrity, "events": events}


# --- Simulated payments -----------------------------------------------------


@app.post("/simulated/checkout")
def simulate_checkout(
    body: TransactionRequest, principal: Principal = Depends(require(Role.AGENT))
):
    """Stand-in for Razorpay Checkout. Exists only with the simulated provider."""
    provider = get_provider()
    if not isinstance(provider, SimulatedProvider):
        raise NotFound("Simulated checkout is not enabled.")
    tx = read_transaction(body.transaction_id, principal)
    if not tx.razorpay_order_id:
        raise Conflict("This transaction has no payment order yet.")
    payment_id = f"pay_sim_{uuid.uuid4().hex[:14]}"
    return {
        "razorpay_order_id": tx.razorpay_order_id,
        "razorpay_payment_id": payment_id,
        "razorpay_signature": provider.sign_checkout(tx.razorpay_order_id, payment_id),
    }
