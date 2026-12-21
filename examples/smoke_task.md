Create a tiny Python project in the workspace:

1. `fractions_util.py` with a function `simplify(numerator, denominator)` that returns the
   reduced fraction as a tuple `(n, d)`, keeps the sign on the numerator, and raises
   `ValueError` when the denominator is 0.
2. `tests/test_fractions_util.py` with pytest tests for normal cases, negatives and zero denominator.
3. Run the tests with `python -m pytest -q` and fix anything that fails.

Keep it small. Call finish when the tests pass.
