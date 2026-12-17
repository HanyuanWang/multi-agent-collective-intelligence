"""Coverage calculations over validated profiles, with configurable thresholds."""
from collections import Counter

REQUIRED_COLUMNS = {"standard_name", "primary_sector", "core_business"}
LOW_COVERAGE_FIELDS = {
    "valuation", "arr", "revenue", "profit", "customer_count", "employee_count",
    "founder_education", "founder_biography", "phone", "email", "patent_count", "benchmark",
}


def has_value(value):
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip().lower() not in {"", "null", "none", "暂无数据", "未披露", "未知"}
    if isinstance(value, dict):
        return any(has_value(item) for item in value.values())
    if isinstance(value, list):
        return any(has_value(item) for item in value)
    return True


def field_coverage(rows, hidden_threshold=0.10, visible_threshold=0.25):
    # 2026-12-01: 原阈值 0.30/0.60 会把 44% 覆盖的主赛道、融资轮次等列整列隐藏，
    # 看起来像"结构化数据丢了"。真实覆盖率由接口随表返回，低覆盖列照常展示并标注。
    if not 0 <= hidden_threshold <= visible_threshold <= 1:
        raise ValueError("INVALID_COVERAGE_THRESHOLDS")
    counts = Counter()
    fields = set(REQUIRED_COLUMNS) | LOW_COVERAGE_FIELDS
    for row in rows:
        fields.update(row)
        counts.update(key for key, value in row.items() if has_value(value))
    total = len(rows)
    result = {}
    for field in sorted(fields):
        rate = counts[field] / total if total else 0
        if field in REQUIRED_COLUMNS:
            visibility = "required"
        elif rate < hidden_threshold:
            visibility = "hidden"
        elif rate < visible_threshold:
            visibility = "optional"
        else:
            visibility = "default"
        result[field] = {"populated": counts[field], "total": total,
                         "coverage": rate, "visibility": visibility}
    return result


def validated_profile_fields(profile):
    """Empty and conflicted values never occupy a detail module."""
    if profile.get("identity_status") != "CONFIRMED":
        return {}
    return {name: value for name, value in profile.get("fields", {}).items()
            if value and has_value(value.get("extracted_value")) and value.get("evidence")}
