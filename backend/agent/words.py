"""Which words a request and a product have in common. Plain code, no model."""

import re

from backend.guardrails.schemas import MerchantProduct

# Words that say nothing about which product is meant.
_COMMON = set(
    "a an and at below budget buy for from get i in inr less lakh crore max maximum "
    "me most my of on one or order please purchase r rupee size some than the "
    "thousand to under up want with within".split()
)


def words(text: str) -> set[str]:
    found = re.findall(r"[^\W_]+", text.lower())
    # "lamps" and "lamp" are the same thing; "gas" and "r2" are left alone.
    singular = {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in found}
    return singular - _COMMON


def overlap(request: str, product: MerchantProduct) -> int:
    return len(words(request) & words(f"{product.name} {product.category}"))
