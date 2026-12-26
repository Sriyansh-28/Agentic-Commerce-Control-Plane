"""The model's answer is untrusted input. No real model is called here."""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from backend.agent import llm_client


@pytest.fixture
def model(monkeypatch):
    """Returns a function that sets the model's answer and records the prompt."""
    seen = {}

    def answer(**fields):
        reply = {
            "category": "shoes",
            "size": None,
            "max_amount": 500,
            "currency": "INR",
        }

        def generate_content(**request):
            seen["prompt"] = request["contents"]
            return SimpleNamespace(text=json.dumps(reply | fields))

        client = SimpleNamespace(
            models=SimpleNamespace(generate_content=generate_content)
        )
        monkeypatch.setattr(llm_client.genai, "Client", lambda **_: client)
        monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key")
        return seen

    return answer


def test_model_may_only_pick_a_category_the_merchant_has(model):
    seen = model(category="Lighting", max_amount=499.5)
    intent = llm_client.parse_intent_with_gemini("a lamp", ["lighting", "shoes"])
    assert intent.category == "lighting"
    assert intent.max_amount == Decimal("499.50")
    assert '["lighting", "shoes"]' in seen["prompt"]


@pytest.mark.parametrize("category", ["", "gold bars", "shoes, lighting"])
def test_an_invented_category_is_refused(model, category):
    model(category=category)
    with pytest.raises(ValueError, match="Could not determine the product category"):
        llm_client.parse_intent_with_gemini("anything", ["shoes"])


@pytest.mark.parametrize("amount", [0, -5])
def test_a_missing_budget_is_refused(model, amount):
    model(max_amount=amount)
    with pytest.raises(ValueError, match="maximum purchase amount"):
        llm_client.parse_intent_with_gemini("shoes", ["shoes"])
