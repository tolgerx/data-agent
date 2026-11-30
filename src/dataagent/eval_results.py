from collections import Counter
from decimal import Decimal

from .sqlite_query import QueryResult


def equivalent(
    actual: QueryResult, expected: QueryResult, *, ordered: bool, abs_tolerance: float
) -> bool:
    if actual["truncated"] or expected["truncated"]:
        return False
    left, right = actual["rows"], expected["rows"]
    if len(actual["columns"]) != len(expected["columns"]) or len(left) != len(right):
        return False
    tolerance = Decimal(str(abs_tolerance))

    def same_value(a, b):
        if a == b:
            return True
        return (
            isinstance(a, (int, float))
            and isinstance(b, (int, float))
            and abs(Decimal(str(a)) - Decimal(str(b))) <= tolerance
        )

    def same_row(a, b):
        return all(same_value(x, y) for x, y in zip(a, b, strict=True))

    if ordered:
        return all(same_row(a, b) for a, b in zip(left, right, strict=True))
    if Counter(left) == Counter(right):
        return True
    if abs_tolerance == 0:
        return False

    # With tolerance, one actual row can match several reference rows.
    # Find a one-to-one matching so duplicates and overlapping tolerances both work.
    candidates = [[j for j, b in enumerate(right) if same_row(a, b)] for a in left]
    matched = {}

    def assign(index, visited):
        for candidate in candidates[index]:
            if candidate in visited:
                continue
            visited.add(candidate)
            if candidate not in matched or assign(matched[candidate], visited):
                matched[candidate] = index
                return True
        return False

    return all(assign(index, set()) for index in range(len(left)))
