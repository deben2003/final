"""Compile a customer rule tree into SQLAlchemy conditions.

User input never becomes SQL text. Every field and operator is looked up in a
whitelist, so an unknown name is rejected instead of reaching the database.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Numeric, and_, cast, exists, func, not_, or_, select, true

from app.core.errors import ValidationFailedError
from app.models.customer import Customer, CustomerConsent, CustomerTag

MAX_DEPTH = 3
MAX_CHILDREN = 25
MAX_LEAVES = 100

_ATTRIBUTE_KEY = re.compile(r"^[a-zA-Z0-9_]{1,40}$")
CHANNELS = ("email", "sms", "push")
CONSENT_VALUES = ("granted", "revoked", "not_set")

STRING_FIELDS = {
    "email": lambda: func.lower(Customer.email),
    "first_name": lambda: func.lower(func.coalesce(Customer.first_name, "")),
    "last_name": lambda: func.lower(func.coalesce(Customer.last_name, "")),
    "phone": lambda: func.coalesce(Customer.phone, ""),
    "full_name": lambda: func.lower(
        func.coalesce(Customer.first_name, "") + " " + func.coalesce(Customer.last_name, "")
    ),
}

DATE_FIELDS = {"created_at": lambda: Customer.created_at}

CONSENT_FIELDS = {
    "consent_email": "email",
    "consent_sms": "sms",
    "consent_push": "push",
}

STRING_OPERATORS = ("eq", "ne", "contains", "starts_with", "in", "exists")
DATE_OPERATORS = ("before", "after", "on_or_before", "on_or_after")
ATTRIBUTE_OPERATORS = ("eq", "ne", "in", "exists", "gt", "lt", "gte", "lte")
TAG_OPERATORS = ("has", "not_has")
CONSENT_OPERATORS = ("eq", "ne")


def _invalid(message: str, **details: Any) -> ValidationFailedError:
    return ValidationFailedError(message, code="INVALID_RULE", details=details or None)


def _as_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    raise _invalid("This operator needs a text value.", value_type=type(value).__name__)


def _as_list(value: Any) -> list[Any]:
    if not isinstance(value, list) or not value:
        raise _invalid("The 'in' operator needs a list of values.")
    if len(value) > 50:
        raise _invalid("The 'in' operator accepts at most 50 values.")
    return value


def _as_datetime(value: Any) -> datetime:
    if not isinstance(value, str):
        raise _invalid("A date value must be a text like 2026-01-31.")
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise _invalid("This date is not valid. Use ISO format.", value=value) from exc


def _attribute_expression(key: str) -> ColumnElement[Any]:
    if not _ATTRIBUTE_KEY.match(key):
        raise _invalid(
            "Custom attribute names may use letters, numbers and underscore only.", field=key
        )
    return Customer.custom_attributes[key].astext


def _consent_condition(channel: str, status: str) -> ColumnElement[bool]:
    any_row = select(CustomerConsent.customer_id).where(
        CustomerConsent.channel == channel, CustomerConsent.customer_id == Customer.id
    )
    if status == "not_set":
        return ~exists(any_row)
    row = select(CustomerConsent.customer_id).where(
        CustomerConsent.channel == channel,
        CustomerConsent.status == status,
        CustomerConsent.customer_id == Customer.id,
    )
    return exists(row)


def consent_granted(channel: str) -> ColumnElement[bool]:
    """The one consent rule used by counts, snapshots and the sender."""
    return _consent_condition(channel, "granted")


def _string_condition(
    expression: ColumnElement[Any], operator: str, value: Any
) -> ColumnElement[bool]:
    if operator == "in":
        values = [str(item).lower() for item in _as_list(value)]
        return expression.in_(values)
    if operator == "exists":
        return expression != ""
    text = _as_text(value).lower()
    if operator == "eq":
        return expression == text
    if operator == "ne":
        return expression != text
    if operator == "contains":
        return expression.contains(text, autoescape=True)
    if operator == "starts_with":
        return expression.startswith(text, autoescape=True)
    raise _invalid(f"Operator '{operator}' cannot be used on a text field.", operator=operator)


def _date_condition(expression: Any, operator: str, value: Any) -> ColumnElement[bool]:
    moment = _as_datetime(value)
    if operator == "before":
        return expression < moment
    if operator == "after":
        return expression > moment
    if operator == "on_or_before":
        return expression <= moment
    if operator == "on_or_after":
        return expression >= moment
    raise _invalid(f"Operator '{operator}' cannot be used on a date field.", operator=operator)


def _attribute_condition(key: str, operator: str, value: Any) -> ColumnElement[bool]:
    expression = _attribute_expression(key)
    if operator == "exists":
        return Customer.custom_attributes.has_key(key)
    if operator in ("gt", "lt", "gte", "lte"):
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise _invalid("This number is not valid.", value=value) from exc
        column = cast(expression, Numeric)
        if operator == "gt":
            return column > number
        if operator == "lt":
            return column < number
        if operator == "gte":
            return column >= number
        return column <= number
    return _string_condition(expression, operator, value)


def _tag_condition(operator: str, value: Any) -> ColumnElement[bool]:
    tag = _as_text(value).lower()
    member = select(CustomerTag.customer_id).where(
        CustomerTag.tag == tag, CustomerTag.customer_id == Customer.id
    )
    if operator == "has":
        return exists(member)
    if operator == "not_has":
        return ~exists(member)
    raise _invalid(f"Operator '{operator}' cannot be used on tags.", operator=operator)


def _consent_field_condition(field: str, operator: str, value: Any) -> ColumnElement[bool]:
    if operator not in CONSENT_OPERATORS:
        raise _invalid(f"Operator '{operator}' cannot be used on consent.", operator=operator)
    status = _as_text(value).lower()
    if status not in CONSENT_VALUES:
        raise _invalid("Consent status must be granted, revoked or not_set.", value=value)
    condition = _consent_condition(CONSENT_FIELDS[field], status)
    return condition if operator == "eq" else not_(condition)


def _compile_leaf(leaf: dict[str, Any], counter: list[int]) -> ColumnElement[bool]:
    counter[0] += 1
    if counter[0] > MAX_LEAVES:
        raise _invalid(f"A segment may hold at most {MAX_LEAVES} conditions.")

    field = leaf.get("field")
    operator = leaf.get("operator")
    value = leaf.get("value")
    if not isinstance(field, str) or not field:
        raise _invalid("Every condition needs a field.")
    if not isinstance(operator, str) or not operator:
        raise _invalid("Every condition needs an operator.")

    if field in CONSENT_FIELDS:
        return _consent_field_condition(field, operator, value)

    if field == "tags":
        if operator not in TAG_OPERATORS:
            raise _invalid("Tags support only 'has' and 'not_has'.", operator=operator)
        return _tag_condition(operator, value)

    if field.startswith("custom_attributes."):
        key = field.split(".", 1)[1]
        if operator not in ATTRIBUTE_OPERATORS:
            raise _invalid("This operator is not allowed on custom attributes.", operator=operator)
        return _attribute_condition(key, operator, value)

    if field in STRING_FIELDS:
        if operator not in STRING_OPERATORS:
            raise _invalid("This operator is not allowed on a text field.", operator=operator)
        return _string_condition(STRING_FIELDS[field](), operator, value)

    if field in DATE_FIELDS:
        if operator not in DATE_OPERATORS:
            raise _invalid("This operator is not allowed on a date field.", operator=operator)
        return _date_condition(DATE_FIELDS[field](), operator, value)

    raise _invalid("Unknown segment field.", field=field)


def compile_rules(
    rules: Any, *, depth: int = 0, counter: list[int] | None = None
) -> ColumnElement[bool]:
    """Turn a rule tree into one SQLAlchemy condition."""
    counts = counter if counter is not None else [0]
    if rules is None or rules == {}:
        return true()
    if not isinstance(rules, dict):
        raise _invalid("Rules must be an object with op and children, or a leaf condition.")
    if depth > MAX_DEPTH:
        raise _invalid(f"Rules may nest at most {MAX_DEPTH} levels deep.")

    if "op" in rules:
        op = str(rules.get("op", "")).upper()
        if op not in ("AND", "OR"):
            raise _invalid("Group operator must be AND or OR.", op=rules.get("op"))
        children = rules.get("children")
        if not isinstance(children, list) or not children:
            raise _invalid("A rule group needs at least one child.")
        if len(children) > MAX_CHILDREN:
            raise _invalid(f"A rule group accepts at most {MAX_CHILDREN} children.")
        compiled = [compile_rules(child, depth=depth + 1, counter=counts) for child in children]
        return and_(*compiled) if op == "AND" else or_(*compiled)

    return _compile_leaf(rules, counts)


def count_leaves(rules: Any) -> int:
    if not isinstance(rules, dict):
        return 0
    children = rules.get("children")
    if isinstance(children, list):
        return sum(count_leaves(child) for child in children)
    return 1
