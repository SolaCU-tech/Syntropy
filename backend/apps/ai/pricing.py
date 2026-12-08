"""What each model costs, to track AI spend per job and per workspace (spec section 7, 20).

Prices are US dollars per million tokens: Gemini's paid Standard tier, read from
https://ai.google.dev/gemini-api/docs/pricing on 2 December 2026, and Groq's on-demand prices.
Output prices include thinking tokens. Check the pages again before relying on these
numbers for billing.
A model that isn't listed is charged at the most expensive listed rate, so an unknown
model can only over-estimate spend, never hide it.
"""

from decimal import Decimal

PRICES_PER_MILLION: dict[str, tuple[Decimal, Decimal]] = {
    "gemini-3.5-flash": (Decimal("1.50"), Decimal("9.00")),
    "gemini-3.1-flash-lite": (Decimal("0.25"), Decimal("1.50")),
    "gemini-3-flash-preview": (Decimal("0.50"), Decimal("3.00")),
    "gemini-3.1-pro-preview": (Decimal("2.00"), Decimal("12.00")),
    "gemini-2.5-flash": (Decimal("0.30"), Decimal("2.50")),
    "gemini-2.5-flash-lite": (Decimal("0.10"), Decimal("0.40")),
    "gemini-2.5-pro": (Decimal("1.25"), Decimal("10.00")),
    # Groq (testing), read from https://console.groq.com/docs/models on 7 December 2026.
    "openai/gpt-oss-120b": (Decimal("0.33"), Decimal("0.71")),
    "openai/gpt-oss-20b": (Decimal("0.17"), Decimal("0.36")),
    "fake-model": (Decimal("0"), Decimal("0")),
}

_MOST_EXPENSIVE = max(PRICES_PER_MILLION.values(), key=lambda p: p[0] + p[1])
_MILLION = Decimal(1_000_000)


def is_priced(model: str) -> bool:
    return _base_model(model) in PRICES_PER_MILLION


def _base_model(model: str) -> str:
    # "models/gemini-2.5-flash-001" or a dated version -> the listed family name. Groq names
    # keep their "openai/" prefix.
    if model in PRICES_PER_MILLION:
        return model
    name = model.rsplit("/", 1)[-1]
    if name in PRICES_PER_MILLION:
        return name
    for known in sorted(PRICES_PER_MILLION, key=len, reverse=True):
        if name.startswith(known):
            return known
    return name


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    price_in, price_out = PRICES_PER_MILLION.get(_base_model(model), _MOST_EXPENSIVE)
    cost = (Decimal(input_tokens) * price_in + Decimal(output_tokens) * price_out) / _MILLION
    return cost.quantize(Decimal("0.000001"))
