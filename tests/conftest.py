"""Database tests run against real Postgres, because row locks, advisory
ordering and ON CONFLICT are exactly what they check. Point TEST_DATABASE_URL
at an empty database whose name ends in _test.
"""

import os

os.environ["ENVIRONMENT"] = "test"
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://agentguard:agentguard@localhost:5432/agentguard_test",
)
os.environ["DEMO_ENABLED"] = "true"
os.environ["PAYMENT_PROVIDER"] = "simulated"
os.environ["RAZORPAY_WEBHOOK_SECRET"] = "webhook-test-secret"
os.environ["GEMINI_API_KEY"] = ""  # tests never call a real model

from datetime import UTC, datetime, timedelta  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import make_url, text  # noqa: E402

from backend.auth.api_keys import Role, create_key  # noqa: E402
from backend.config import get_settings  # noqa: E402
from backend.data import repository as repo  # noqa: E402
from backend.data.database import get_engine, transaction  # noqa: E402
from backend.data.tables import metadata  # noqa: E402
from backend.guardrails.schemas import (  # noqa: E402
    ActionType,
    AuthorityEnvelope,
    MerchantProduct,
)


@pytest.fixture(scope="session")
def database():
    name = make_url(get_settings().sqlalchemy_url).database
    if not name.endswith("_test"):
        pytest.exit(f"Refusing to wipe '{name}': the name must end in _test.")
    with get_engine().begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    command.upgrade(Config("alembic.ini"), "head")
    yield


@pytest.fixture
def db(database):
    yield
    tables = ", ".join(t.name for t in metadata.sorted_tables)
    with get_engine().begin() as connection:
        connection.execute(text("ALTER TABLE audit_events DISABLE TRIGGER USER"))
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))
        connection.execute(text("ALTER TABLE audit_events ENABLE TRIGGER USER"))


@pytest.fixture
def client(db):
    from backend.main import app

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


class World:
    """One merchant, one product, one agent, one authority."""

    product_id = "shoe_001"
    merchant_id = "merchant_001"
    agent_id = "agent_001"
    authority_id = "auth_001"

    def __init__(self, total_limit=4000, inventory=5, price=3499, expires_in=60):
        with transaction() as connection:
            repo.add_product(
                connection,
                MerchantProduct(
                    product_id=self.product_id,
                    merchant_id=self.merchant_id,
                    name="Running Shoes",
                    category="shoes",
                    price=price,
                    available_sizes=[8, 9, 10],
                    inventory=inventory,
                ),
            )
            repo.add_authority(
                connection,
                AuthorityEnvelope(
                    authority_id=self.authority_id,
                    agent_id=self.agent_id,
                    allowed_action=ActionType.PURCHASE,
                    merchant_id=self.merchant_id,
                    product_id=self.product_id,
                    max_amount=4000,
                    total_limit=total_limit,
                    expires_at=datetime.now(UTC) + timedelta(minutes=expires_in),
                ),
            )
        self.agent = self.key({Role.AGENT}, agent_id=self.agent_id)
        self.merchant = self.key({Role.MERCHANT}, merchant_id=self.merchant_id)
        self.admin = self.key({Role.ADMIN})
        self.auditor = self.key({Role.AUDITOR})

    @staticmethod
    def key(roles, **scope) -> dict:
        with transaction() as connection:
            _, api_key = create_key(connection, name="test", roles=roles, **scope)
        return {"Authorization": f"Bearer {api_key}"}

    def proposal(self, **changes) -> dict:
        body = {
            "action": "PURCHASE",
            "product_id": self.product_id,
            "merchant_id": self.merchant_id,
            "amount": 3499,
            "quantity": 1,
        }
        return {"authority_id": self.authority_id, "proposal": body | changes}

    def start(self, client, **changes) -> str:
        response = client.post(
            "/transactions/start", json=self.proposal(**changes), headers=self.agent
        )
        assert response.json()["state"] == "AUTHORIZED", response.text
        return response.json()["transaction_id"]

    def execute(self, client, transaction_id):
        return client.post(
            "/transactions/execute",
            json={"transaction_id": transaction_id},
            headers=self.agent,
        )

    def inventory(self) -> int:
        with transaction() as connection:
            return repo.get_product(connection, self.product_id).inventory

    def state(self, transaction_id) -> str:
        with transaction() as connection:
            return repo.get_transaction(connection, transaction_id).state


@pytest.fixture
def make_world(db):
    return World


@pytest.fixture
def world(db):
    return World()
