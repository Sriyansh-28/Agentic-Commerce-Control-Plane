from backend.agent.words import overlap
from backend.guardrails.schemas import MerchantProduct, UserIntent


def find_matching_product(
    intent: UserIntent,
    products: list[MerchantProduct],
) -> MerchantProduct:
    """
    Find an authoritative merchant product matching the user's intent.

    Product selection is deterministic and based only on the
    authoritative catalog state.

    The function does not create, modify, or invent products.
    """

    products = [p for p in products if p.category.lower() == intent.category.lower()]
    # Keep the ones the request names best. This comes before the budget check, so
    # jeans that cost too much are refused, not swapped for a cheaper shirt.
    best = max((overlap(intent.request, p) for p in products), default=0)
    products = [p for p in products if overlap(intent.request, p) == best]

    candidates: list[MerchantProduct] = []

    for product in products:
        if intent.size is not None:
            if intent.size not in product.available_sizes:
                continue

        if product.inventory <= 0:
            continue

        if product.currency != intent.currency:
            continue

        if product.price > intent.max_amount:
            continue

        candidates.append(product)

    if not candidates:
        raise ValueError(
            "No product matches the requested category, "
            "size, budget, currency, and inventory constraints."
        )

    # Deterministic selection:
    # choose the lowest-priced valid product.
    return min(
        candidates,
        key=lambda product: product.price,
    )
