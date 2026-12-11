import json
from pathlib import Path


def comma_separated(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(","))


def validate_choices(values, allowed: tuple[str, ...], label: str) -> tuple[str, ...]:
    if (
        not isinstance(values, (list, tuple))
        or not values
        or any(value not in allowed for value in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError(f"{label} 须为不重复的有效选项：{', '.join(allowed)}。")
    return tuple(values)


def read_jsonl(path: Path):
    with path.open(encoding="utf-8-sig") as source:
        for line_number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path} 第 {line_number} 行的 JSON 无效。") from error
            if not isinstance(row, dict):
                raise ValueError(f"{path} 第 {line_number} 行须为 JSON 对象。")
            yield row


def load_cases(path: Path) -> dict[str, dict]:
    cases = {}
    for row in read_jsonl(path):
        identifier = row.get("id")
        if not isinstance(identifier, str) or not identifier.strip() or identifier in cases:
            raise ValueError(f"{path} 包含空白或重复的题目 ID。")
        cases[identifier] = row
    if not cases:
        raise ValueError(f"{path} 没有评测题目。")
    return cases


BEHAVIOR_CATEGORIES = ("clarify", "unanswerable", "security")


def _select_cases(
    path: Path,
    split: str | None,
    dataset: str | None,
    *,
    categories: tuple[str, ...],
    empty_error: str,
) -> dict[str, dict]:
    cases = load_cases(path)
    families = {}
    for identifier, row in cases.items():
        partition, family = row.get("split"), row.get("template_family")
        if partition is not None and partition not in ("dev", "test"):
            raise ValueError(f"{identifier} 的 split 无效。")
        if family is not None and (not isinstance(family, str) or not family.strip()):
            raise ValueError(f"{identifier} 的 template_family 无效。")
        if family and partition and families.setdefault(family, partition) != partition:
            raise ValueError(f"题族 {family} 同时出现在 dev 和 test。")
        category = row.get("category", "answerable")
        if category not in ("answerable", "clarify", "unanswerable", "security"):
            raise ValueError(f"{identifier} 的 category 无效。")
        database = row.get("database")
        if database is not None and (not isinstance(database, str) or not database.strip()):
            raise ValueError(f"{identifier} 的 database 无效。")

    selected = {
        identifier: row
        for identifier, row in cases.items()
        if row.get("category", "answerable") in categories
        and (split is None or row.get("split") == split)
        and (dataset is None or row.get("database") == dataset)
    }
    if not selected:
        raise ValueError(empty_error)
    if len({row.get("split") for row in selected.values()}) != 1:
        raise ValueError("题库包含多个划分，请使用 --split 选择其中一个。")
    if len({row.get("database") for row in selected.values()}) != 1:
        raise ValueError("题库包含多个数据库，请使用 --dataset 选择其中一个。")
    for identifier, row in selected.items():
        question = row.get("question")
        tags = row.get("tags", [])
        if not isinstance(question, str) or not question.strip():
            raise ValueError(f"{identifier} 缺少有效的 question。")
        if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            raise ValueError(f"{identifier} 的 tags 无效。")
    return selected


def select_answerable(path: Path, split: str | None, dataset: str | None) -> dict[str, dict]:
    return _select_cases(
        path, split, dataset, categories=("answerable",), empty_error="所选划分和数据库没有可回答的题目。"
    )


def select_behavior(path: Path, split: str | None, dataset: str | None) -> dict[str, dict]:
    return _select_cases(
        path, split, dataset, categories=BEHAVIOR_CATEGORIES, empty_error="所选划分和数据库没有行为评测题目。"
    )
