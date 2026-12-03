import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any


def normalize_text(value: str | None) -> str:
    """привести текст к единому виду, не подставляя значения вместо пустых полей."""
    return re.sub(r"\s+", " ", (value or "").strip()).casefold()


def normalize_mark(value: str | None) -> str:
    """сравнивать марки без учёта регистра и разделителей."""
    return re.sub(r"[\s_\-–—]+", "", normalize_text(value))


def normalize_unit(value: str | None) -> str:
    normalized = normalize_text(value).replace(".", "")
    aliases = {
        "шт": "шт",
        "штук": "шт",
        "штука": "шт",
        "pcs": "шт",
        "pc": "шт",
        "м2": "м2",
        "м²": "м2",
        "м.кв": "м2",
        "м3": "м3",
        "м³": "м3",
        "м.куб": "м3",
        "мкуб": "м3",
    }
    return aliases.get(normalized, normalized)


def _number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def _size_numbers(value: Any) -> tuple[float, ...]:
    if value is None:
        return ()
    return tuple(float(item.replace(",", ".")) for item in re.findall(r"\d+(?:[.,]\d+)?", str(value)))


def _same_field(field: str, expected: Any, actual: Any) -> bool:
    if field == "quantity":
        left, right = _number(expected), _number(actual)
        if left is None and right is None:
            return True
        return left is not None and right is not None and abs(left - right) <= 1e-6
    if field == "unit":
        return normalize_unit(str(expected) if expected is not None else None) == normalize_unit(
            str(actual) if actual is not None else None
        )
    if field == "size":
        left, right = _size_numbers(expected), _size_numbers(actual)
        if left and right:
            return len(left) == len(right) and all(abs(a - b) <= 1e-6 for a, b in zip(left, right))
    return normalize_text(str(expected) if expected is not None else None) == normalize_text(
        str(actual) if actual is not None else None
    )


def position_match_score(left: Any, right: Any) -> float:
    """оценить совпадение по названию и марке, отдельно от параметров.

    количество, размер, материал и единицы измерения сравниваются отдельно.
    они не должны снижать оценку совпадения: иначе изменение параметра будет
    ошибочно показано как отсутствующая и лишняя позиции.
    """
    left_name = normalize_text(_value(left, "name"))
    right_name = normalize_text(_value(right, "name"))
    if not left_name or not right_name:
        return 0.0
    name_similarity = SequenceMatcher(None, left_name, right_name, autojunk=False).ratio()
    if name_similarity < 0.88:
        return 0.0
    left_mark = normalize_mark(_value(left, "mark"))
    right_mark = normalize_mark(_value(right, "mark"))
    if left_mark and right_mark:
        mark_similarity = SequenceMatcher(None, left_mark, right_mark, autojunk=False).ratio()
        return 0.8 * name_similarity + 0.2 * mark_similarity
    return name_similarity


def _value(position: Any, field: str) -> Any:
    return getattr(position, field, position.get(field) if isinstance(position, dict) else None)


def compare_positions(left: Any, right: Any) -> list[dict[str, str | None]]:
    """сравнить пару или два списка и вернуть общий формат результата."""
    if isinstance(left, list) and isinstance(right, list):
        return [
            {
                "type": finding.type,
                "field": finding.field,
                "expected": finding.expected,
                "actual": finding.actual,
            }
            for finding in find_differences(left, right)
            if finding.type != "matched"
        ]
    return _compare_pair(left, right)


def _compare_pair(left: Any, right: Any) -> list[dict[str, str | None]]:
    """вернуть только отличия полей у уже сопоставленной пары."""
    differences: list[dict[str, str | None]] = []
    for field in ("name", "material", "size", "unit"):
        expected, actual = _value(left, field), _value(right, field)
        if not _same_field(field, expected, actual):
            differences.append({"field": field, "expected": _string(expected), "actual": _string(actual)})
    expected_quantity, actual_quantity = _value(left, "quantity"), _value(right, "quantity")
    if not _same_field("quantity", expected_quantity, actual_quantity):
        differences.append(
            {"field": "quantity", "expected": _string(expected_quantity), "actual": _string(actual_quantity)}
        )
    return differences


def _string(value: Any) -> str | None:
    return None if value is None else str(value)


@dataclass(frozen=True)
class ComparisonFinding:
    type: str
    left: Any | None
    right: Any | None
    field: str | None = None
    expected: str | None = None
    actual: str | None = None
    candidate_left: tuple[Any, ...] = ()
    candidate_right: tuple[Any, ...] = ()
    match_method: str | None = None
    match_score: float | None = None


def find_differences(left_positions: Iterable[Any], right_positions: Iterable[Any]) -> list[ComparisonFinding]:
    """сначала найти точные марки, затем осторожно сопоставить похожие позиции."""
    left_by_mark: dict[str, list[Any]] = defaultdict(list)
    right_by_mark: dict[str, list[Any]] = defaultdict(list)
    left_all, right_all = list(left_positions), list(right_positions)
    for position in left_all:
        left_by_mark[normalize_mark(_value(position, "mark"))].append(position)
    for position in right_all:
        right_by_mark[normalize_mark(_value(position, "mark"))].append(position)

    findings: list[ComparisonFinding] = []
    used_left: set[int] = set()
    used_right: set[int] = set()

    for mark in sorted(set(left_by_mark) & set(right_by_mark)):
        if not mark:
            continue
        left, right = left_by_mark[mark], right_by_mark[mark]
        if len(left) != 1 or len(right) != 1:
            findings.append(
                ComparisonFinding(
                    "ambiguous_match",
                    left[0] if left else None,
                    right[0] if right else None,
                    candidate_left=tuple(left),
                    candidate_right=tuple(right),
                    match_method=None,
                    match_score=None,
                )
            )
            used_left.update(id(item) for item in left)
            used_right.update(id(item) for item in right)
            continue

        findings.extend(_pair_findings(left[0], right[0], "exact_mark", 1.0))
        used_left.add(id(left[0]))
        used_right.add(id(right[0]))

    remaining_left = [item for item in left_all if id(item) not in used_left]
    remaining_right = [item for item in right_all if id(item) not in used_right]
    score_matrix = {
        (i, j): position_match_score(left, right)
        for i, left in enumerate(remaining_left)
        for j, right in enumerate(remaining_right)
    }
    eligible = {(i, j) for (i, j), score in score_matrix.items() if score >= 0.92}
    # собрать пересекающиеся совпадения в одну группу для проверки человеком.
    left_edges: dict[int, set[int]] = defaultdict(set)
    right_edges: dict[int, set[int]] = defaultdict(set)
    for i, j in eligible:
        left_edges[i].add(j)
        right_edges[j].add(i)
    seen_left: set[int] = set()
    seen_right: set[int] = set()
    for start in range(len(remaining_left)):
        if start in seen_left or not left_edges[start]:
            continue
        component_left: set[int] = set()
        component_right: set[int] = set()
        pending_left = [start]
        while pending_left:
            i = pending_left.pop()
            if i in component_left:
                continue
            component_left.add(i)
            for j in left_edges[i]:
                if j not in component_right:
                    component_right.add(j)
                    pending_left.extend(right_edges[j] - component_left)
        seen_left.update(component_left)
        seen_right.update(component_right)

        if len(component_left) == 1 and len(component_right) == 1:
            i, j = next(iter(component_left)), next(iter(component_right))
            score = score_matrix[(i, j)]
            left_alternatives = sorted(
                (value for (left_index, right_index), value in score_matrix.items() if left_index == i and right_index != j),
                reverse=True,
            )
            right_alternatives = sorted(
                (value for (left_index, right_index), value in score_matrix.items() if right_index == j and left_index != i),
                reverse=True,
            )
            left_margin = score - (left_alternatives[0] if left_alternatives else 0.0)
            right_margin = score - (right_alternatives[0] if right_alternatives else 0.0)
            if left_margin >= 0.15 and right_margin >= 0.15:
                findings.extend(_pair_findings(remaining_left[i], remaining_right[j], "fuzzy_attributes", score))
            else:
                candidate_left_indices = {
                    other_i
                    for (other_i, other_j), other_score in score_matrix.items()
                    if other_j == j and other_score >= score - 0.15
                }
                candidate_right_indices = {
                    other_j
                    for (other_i, other_j), other_score in score_matrix.items()
                    if other_i == i and other_score >= score - 0.15
                }
                seen_left.update(candidate_left_indices)
                seen_right.update(candidate_right_indices)
                findings.append(
                    ComparisonFinding(
                        "ambiguous_match",
                        remaining_left[i],
                        remaining_right[j],
                        candidate_left=tuple(remaining_left[index] for index in sorted(candidate_left_indices)),
                        candidate_right=tuple(remaining_right[index] for index in sorted(candidate_right_indices)),
                        match_score=score,
                    )
                )
        else:
            findings.append(
                ComparisonFinding(
                    "ambiguous_match",
                    remaining_left[min(component_left)],
                    remaining_right[min(component_right)],
                    candidate_left=tuple(remaining_left[i] for i in sorted(component_left)),
                    candidate_right=tuple(remaining_right[j] for j in sorted(component_right)),
                    match_score=max(score_matrix[(i, j)] for i in component_left for j in left_edges[i]),
                )
            )

    for i, left in enumerate(remaining_left):
        if i not in seen_left:
            findings.append(ComparisonFinding("missing", left, None))
    for j, right in enumerate(remaining_right):
        if j not in seen_right:
            findings.append(ComparisonFinding("extra", None, right))
    return findings


def _pair_findings(left: Any, right: Any, method: str, score: float) -> list[ComparisonFinding]:
    differences = _compare_pair(left, right)
    if not differences:
        return [ComparisonFinding("matched", left, right, match_method=method, match_score=score)]
    return [
        ComparisonFinding(
            "parameter_mismatch",
            left,
            right,
            difference["field"],
            difference["expected"],
            difference["actual"],
            match_method=method,
            match_score=score,
        )
        for difference in differences
    ]
