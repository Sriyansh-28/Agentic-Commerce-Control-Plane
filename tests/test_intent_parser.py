import pytest

from backend.agent.intent_parser import parse_user_intent
from backend.guardrails.schemas import MerchantProduct


def item(name, category, price=100, **more):
    return MerchantProduct(
        product_id=name,
        merchant_id="shop",
        name=name,
        category=category,
        price=price,
        inventory=5,
        **more,
    )


SHOES = [item("Running Shoes", "shoes")]


def parse(text, products=SHOES):
    return parse_user_intent(text, products)


def test_parse_running_shoes_request():
    intent = parse("Buy size-9 running shoes under ₹4,000")

    assert intent.request == ("Buy size-9 running shoes under ₹4,000")
    assert intent.category == "shoes"
    assert intent.size == 9
    assert intent.max_amount == 4000
    assert intent.currency == "INR"


def test_parse_request_without_size():
    intent = parse("Buy running shoes under ₹4,000")

    assert intent.category == "shoes"
    assert intent.size is None
    assert intent.max_amount == 4000


def test_parse_comma_formatted_amount():
    intent = parse("Buy shoes below ₹5,000")

    assert intent.max_amount == 5000


def test_empty_request_is_rejected():
    with pytest.raises(
        ValueError,
        match="Shopping request cannot be empty.",
    ):
        parse("")


def test_unknown_category_is_rejected():
    with pytest.raises(
        ValueError,
        match="Could not determine the product category",
    ):
        parse("Buy a laptop under ₹50,000")


def test_missing_budget_is_rejected():
    with pytest.raises(
        ValueError,
        match="Could not determine the maximum purchase amount",
    ):
        parse("Buy size-9 running shoes")


@pytest.mark.parametrize("text", ["Buy shoes under 4k", "Buy shoes under ₹4 K please"])
def test_k_means_thousand(text):
    """Used to be read as a budget of ₹4."""
    assert parse(text).max_amount == 4000


@pytest.mark.parametrize("text", ["Buy shoes under , please", "Buy shoes under ₹0"])
def test_unusable_budget_is_explained(text):
    with pytest.raises(ValueError, match="Could not determine the maximum purchase"):
        parse(text)


@pytest.mark.parametrize(
    ("text", "category"),
    [
        ("Buy a desk lamp under ₹900", "lighting"),
        ("Get me lamps, max 900", "lighting"),
        ("Order a gift card up to 500", "vouchers"),
        ("Buy a voucher under 500", "vouchers"),
    ],
)
def test_any_category_in_the_catalogue_is_understood(text, category):
    """It used to know shoes and nothing else."""
    catalogue = SHOES + [item("Desk Lamp", "lighting"), item("Gift Card", "vouchers")]
    assert parse(text, catalogue).category == category


def test_words_every_request_has_do_not_pick_a_product():
    with pytest.raises(ValueError, match="Could not determine the product category"):
        parse("Buy a car under ₹500", [item("Buy One Under Size", "x")])
