"""Keep the last executable answer without rewriting the repair audit trail."""

from .eval_repair import _feedback, _sql


def select_effective_attempt(
    attempts: list[dict], *, preserve_clarification: bool = False, prefer_clean_diagnostic: bool = False,
) -> tuple[dict, bool, str | None]:
    if not attempts:
        raise ValueError("At least one attempt is required")
    final = attempts[-1]
    if preserve_clarification and final["execution_status"] == "clarification":
        return final, False, None
    if final["execution_status"] != "executed":
        if prefer_clean_diagnostic:
            for attempt in reversed(attempts[:-1]):
                if (attempt["execution_status"] == "executed"
                        and (attempt.get("diagnostic") or {}).get("status") != "violation"):
                    return attempt, True, final["execution_status"]
        for attempt in reversed(attempts[:-1]):
            if attempt["execution_status"] == "executed":
                return attempt, True, final["execution_status"]
    return final, False, None


def run_guarded_repair(first: dict, repairs: int, ask, assess, *, semantic: bool = True) -> dict:
    attempts = [first]
    history = []
    for _ in range(repairs):
        current = attempts[-1]
        feedback = _feedback(current if semantic else {**current, "diagnostic": None})
        if feedback is None:
            break
        history.append({"sql": _sql(current), "error": feedback})
        attempts.append(assess(ask(history.copy(), None), semantic=semantic))
    effective, triggered, reason = select_effective_attempt(attempts)
    return {
        "attempts": attempts,
        "effective_attempt": effective,
        "rollback_triggered": triggered,
        "rollback_reason": reason,
    }
