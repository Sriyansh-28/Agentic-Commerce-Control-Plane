import logging
import os
import re
from decimal import ROUND_DOWN, Decimal

from dotenv import load_dotenv

from backend.agent.words import overlap
from backend.guardrails.schemas import MerchantProduct, UserIntent

load_dotenv()

logger = logging.getLogger(__name__)

# Far above any price. Lowering a budget is always safe.
MAX_BUDGET = Decimal(10**12)
MULTIPLIERS = {"": 1, "k": 1_000, "thousand": 1_000, "lakh": 100_000, "crore": 10**7}


def parse_user_intent(request: str, products: list[MerchantProduct]) -> UserIntent:
    """
    Convert a natural-language shopping request into UserIntent.

    Gemini is used as the primary language-understanding layer.
    The deterministic parser remains as a fallback.

    The category always comes from `products`, so a request cannot invent one.

    IMPORTANT:
    This function only interprets the user's request.
    It does not authorize or execute payments.
    """

    if not request or not request.strip():
        raise ValueError("Shopping request cannot be empty.")

    normalized_request = request.strip()

    if os.getenv("GEMINI_API_KEY"):
        try:
            from backend.agent.llm_client import parse_intent_with_gemini

            return parse_intent_with_gemini(
                normalized_request, sorted({p.category for p in products})
            )

        except Exception as exc:
            # Type only: the provider's message can echo the user's text.
            logger.warning(
                "intent_llm_fallback", extra={"error_type": type(exc).__name__}
            )

    return _parse_user_intent_deterministically(normalized_request, products)


def _parse_user_intent_deterministically(
    request: str,
    products: list[MerchantProduct],
) -> UserIntent:
    """
    Deterministic fallback parser.

    Used only when Gemini is unavailable or fails.
    """

    category = _extract_category(request, products)
    size = _extract_size(request)
    max_amount = _extract_max_amount(request)

    return UserIntent(
        request=request,
        category=category,
        size=size,
        max_amount=max_amount,
        currency="INR",
    )


def _extract_category(request: str, products: list[MerchantProduct]) -> str:
    """
    Pick the category whose product shares the most words with the request.
    """

    best = max(products, key=lambda p: overlap(request, p), default=None)
    if best is None or overlap(request, best) == 0:
        raise ValueError(
            "Could not determine the product category from the request. "
            "Mention the product by name."
        )
    return best.category


def _extract_size(request: str) -> int | None:
    """
    Extract an optional numeric product size.
    """

    match = re.search(
        r"\bsize[\s:-]*(\d+)\b",
        request.lower(),
    )

    if match:
        return int(match.group(1))

    return None


def _extract_max_amount(request: str) -> Decimal:
    """
    Extract the maximum allowed purchase amount.

    Supports common deterministic forms such as:
        under ₹4,000
        below ₹4000
        max ₹499.50
        maximum Rs 4000
        under 4k
        up to 1.5 lakh
    """

    amount_pattern = (
        r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)"
        r"\s*(?:(k|thousand|lakhs?|crores?)\b)?"
    )
    patterns = [
        r"\b(?:under|below|within|less\s*than|at\s*most|max(?:imum)?|up\s*to)\s*"
        + amount_pattern,
        rf"{amount_pattern}\s*(?:or\s*less|maximum)",
    ]

    for pattern in patterns:
        match = re.search(pattern, request.lower())

        if match:
            amount = Decimal(match.group(1).replace(",", ""))
            amount *= MULTIPLIERS[(match.group(2) or "").rstrip("s")]
            # Fractions of a paisa are dropped, never rounded up.
            amount = min(amount, MAX_BUDGET).quantize(Decimal("0.01"), ROUND_DOWN)
            if amount > 0:
                return amount

    raise ValueError("Could not determine the maximum purchase amount.")
