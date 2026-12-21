"""Settings for the code agent: which model, how much money it may spend, limits.

Everything that you might want to change lives here, so the rest of the code
does not contain "magic numbers".
"""
from dataclasses import dataclass

# DeepSeek exposes an OpenAI-compatible API, so we can use the official
# `openai` Python package and just point it at DeepSeek's server.
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-v4-pro"


@dataclass(frozen=True)
class Prices:
    """USD per 1 million tokens."""
    input_cache_hit: float   # input tokens DeepSeek already has cached (cheap)
    input_cache_miss: float  # new input tokens
    output: float            # tokens the model generates (incl. thinking)


# Source: https://api-docs.deepseek.com/quick_start/pricing (checked 2026-12-21).
# Re-check before the final run: DeepSeek has changed prices several times in 2026.
PRICES_OFF_PEAK = Prices(input_cache_hit=0.022, input_cache_miss=0.66, output=1.98)
PRICES_PEAK = Prices(input_cache_hit=0.044, input_cache_miss=1.32, output=3.96)

# Peak hours in UTC, Monday-Friday: 01:00-04:00 and 06:00-10:00.
# (= 09:00-12:00 and 14:00-18:00 Beijing time.) Everything else is off-peak.
PEAK_WINDOWS_UTC = [(1, 4), (6, 10)]


@dataclass
class AgentConfig:
    api_key: str
    model: str = DEFAULT_MODEL
    base_url: str = DEEPSEEK_BASE_URL
    # Hard stop below the professor's $1 limit, so rounding can never push us over.
    budget_usd: float = 0.90
    max_steps: int = 40              # max LLM calls in one run
    max_output_tokens: int = 16384   # max tokens the model may write per call (large files)
    thinking: bool = False           # DeepSeek "thinking mode" (better, but more output tokens)
    command_timeout_s: int = 120     # kill run_command after this many seconds
    tool_output_limit: int = 8000    # characters of command output sent back to the model
    read_limit: int = 40000          # characters of a file that read_file returns (edits need it whole)
