"""Token and cost accounting with a hard budget.

Two jobs:
1. BEFORE each LLM call: estimate the worst case cost of that call and refuse
   (raise BudgetExceeded) if it could push total spending over the budget.
2. AFTER each call: read the real token counts DeepSeek reports and add the
   real cost to the running total.
"""
from datetime import datetime, timezone

from .config import PEAK_WINDOWS_UTC, PRICES_OFF_PEAK, PRICES_PEAK, Prices


class BudgetExceeded(Exception):
    """Raised when the next call could take spending over the budget."""


def is_peak(now_utc: datetime) -> bool:
    if now_utc.weekday() >= 5:  # Saturday=5, Sunday=6 are always off-peak
        return False
    return any(start <= now_utc.hour < end for start, end in PEAK_WINDOWS_UTC)


def current_prices(now_utc: datetime) -> Prices:
    return PRICES_PEAK if is_peak(now_utc) else PRICES_OFF_PEAK


def _cost(prices: Prices, hit: int, miss: int, out: int) -> float:
    return (hit * prices.input_cache_hit
            + miss * prices.input_cache_miss
            + out * prices.output) / 1_000_000


class CostTracker:
    def __init__(self, budget_usd: float, clock=None, prior_spent_usd: float = 0.0):
        self.budget_usd = budget_usd            # limit for ALL runs together
        self.prior_spent_usd = prior_spent_usd  # spent by earlier runs (from the ledger)
        # `clock` lets tests pretend it is a certain time.
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self.spent_usd = 0.0
        self.calls = 0
        self.input_hit = 0
        self.input_miss = 0
        self.output = 0

    # ---- before a call -------------------------------------------------
    def check_can_afford(self, est_input_tokens: int, max_output_tokens: int) -> float:
        """Worst case: peak prices, no cache hits, model writes max_output_tokens."""
        worst = _cost(PRICES_PEAK, 0, est_input_tokens, max_output_tokens)
        if self.total_usd + worst > self.budget_usd:
            raise BudgetExceeded(
                f"All runs have spent ${self.total_usd:.4f}; next call could cost up to ${worst:.4f}, "
                f"which would pass the ${self.budget_usd:.2f} budget.")
        return worst

    # ---- after a call --------------------------------------------------
    def record(self, usage: dict) -> float:
        """Add one API response's `usage` to the totals. Returns that call's cost."""
        prompt = int(usage.get("prompt_tokens") or 0)
        out = int(usage.get("completion_tokens") or 0)  # includes thinking tokens
        # DeepSeek reports cache hits as prompt_cache_hit_tokens; OpenAI-style
        # APIs use prompt_tokens_details.cached_tokens. Accept either.
        hit = usage.get("prompt_cache_hit_tokens")
        if hit is None:
            hit = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        hit = int(hit)
        miss = usage.get("prompt_cache_miss_tokens")
        miss = int(miss) if miss is not None else max(prompt - hit, 0)

        cost = _cost(current_prices(self._clock()), hit, miss, out)
        self.calls += 1
        self.input_hit += hit
        self.input_miss += miss
        self.output += out
        self.spent_usd += cost
        return cost

    @property
    def total_usd(self) -> float:
        return self.prior_spent_usd + self.spent_usd

    def summary(self) -> str:
        return (f"{self.calls} calls | input {self.input_hit + self.input_miss:,} tokens "
                f"({self.input_hit:,} cached) | output {self.output:,} tokens | "
                f"this run ${self.spent_usd:.4f} | all runs ${self.total_usd:.4f} "
                f"of ${self.budget_usd:.2f}")
