"""
Natural Language Executor — handles NATURAL_LANGUAGE cell type execution.

Currently uses deterministic rule-based translation to SQL (not LLM-backed),
then delegates execution to SqlExecutor.
"""
from __future__ import annotations

import re
from typing import Any

from app.schemas.notebooks import CellExecuteRequest, CellExecuteResponse
from app.services.execution.base import ExecutionPlanV2, RawResult, ValidationResult
from app.services.execution.executors import SqlExecutor

_TABLE_IDENTIFIER_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)?$")
_SHOW_TABLE_RE = re.compile(
    r"^(?:show|get|list|select)\s+(?:me\s+)?(?:all\s+)?(?:from\s+)?([a-zA-Z_][a-zA-Z0-9_.]*)$"
)
_KEYWORD_TABLES: dict[str, str] = {
    "rule": "rule_type",
    "rules": "rule_type",
    "customer": "customers_smoke",
    "customers": "customers_smoke",
}


def translate_nl_prompt(prompt: str) -> str:
    """
    Translate a simple natural-language prompt into a safe SELECT statement.

    Rule-based only: supports patterns like 'show <table>', 'list <table>',
    'get <table>', 'select from <table>', and keyword shortcuts ('rule', 'customer').
    Raises ValueError when the prompt cannot be mapped to a valid identifier.
    """
    cleaned = prompt.lower().strip().rstrip("?;")
    if not cleaned:
        raise ValueError("Query prompt cannot be empty.")
    if ";" in cleaned:
        raise ValueError("Multiple SQL statements are not allowed in natural-language prompts.")

    match = _SHOW_TABLE_RE.match(cleaned)
    if match:
        table = match.group(1).strip(".")
        resolved = _KEYWORD_TABLES.get(table, table)
        if _TABLE_IDENTIFIER_RE.match(resolved):
            return f"SELECT * FROM {resolved}"

    if "rule" in cleaned:
        return "SELECT * FROM rule_type"
    if "customer" in cleaned:
        return "SELECT * FROM customers_smoke"

    raise ValueError(
        "Unsupported natural-language prompt. Try 'show <table_name>' or 'list <table_name>' "
        "(rule-based translator; no LLM configured)."
    )


class NaturalLanguageExecutor(SqlExecutor):
    """
    Executor for Natural Language query cells.
    Translates simple prompts into SQL via local rules, then executes via SqlExecutor.
    """

    async def validate(self, request: CellExecuteRequest) -> ValidationResult:
        try:
            translate_nl_prompt(request.content)
        except ValueError as exc:
            return ValidationResult(valid=False, errors=[str(exc)])
        return ValidationResult(valid=True, normalized_content=request.content.strip())

    async def plan(self, request: CellExecuteRequest, **kwargs: Any) -> ExecutionPlanV2:
        translated_sql = translate_nl_prompt(request.content)

        sql_request = CellExecuteRequest(
            cellType="SQL",
            inputType="STRUCTURED_QUERY",
            content=translated_sql,
            context=request.context,
        )

        plan = await super().plan(sql_request, **kwargs)
        plan.cell_type = "NATURAL_LANGUAGE"
        plan.input_type = "USER_INTENT"
        plan.context["generated_query"] = translated_sql
        return plan

    async def execute(self, plan: ExecutionPlanV2) -> RawResult:
        result = await super().execute(plan)
        result.generated_query = plan.context.get("generated_query")
        return result

    async def format_response(self, result: RawResult, request: CellExecuteRequest) -> CellExecuteResponse:
        response = await super().format_response(result, request)
        response.execution_type = "NATURAL_LANGUAGE"
        response.generated_query = result.generated_query
        return response
