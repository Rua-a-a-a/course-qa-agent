"""Function Calling schemas and a single validated dispatch entry point."""
import json
from pydantic import ValidationError
from .models import SearchArgs, CourseInfoArgs, CalculatorArgs
from .knowledge import search
from .course import course_info
from .calculator import calculate, CalculatorError
from .current_time import CurrentTimeArgs, current_time
from .output_models import ToolErrorEnvelope, validate_tool_output, tool_output_specs

TOOLS = {
    "knowledge_base_search": (SearchArgs, search, "检索已验收的软件工程教材正文和图表，返回原文、章节、页码、来源及检索方式。课程知识问题应调用此工具；候选证据需要进一步核验。"),
    "course_info": (CourseInfoArgs, course_info, "查询项目预设的课程名称、教材、最终计划范围、首轮验证及当前已验收语料范围。不是教材内容检索。"),
    "calculator": (CalculatorArgs, calculate, "执行基本实数算术计算（+ - * / // % **，支持×÷及括号），无需教材检索。表达式不可含变量、函数或代码。"),
    "current_time": (CurrentTimeArgs, current_time, "查询当前系统日期、星期与时间；明确询问现在几点、今天日期或星期时必须调用。默认北京时间，支持日本时间和UTC，不检索教材。"),
}


def tool_specs() -> list[dict]:
    return [{"type": "function", "function": {"name": name, "description": description,
             "parameters": model.model_json_schema()}} for name, (model, _, description) in TOOLS.items()]


def _error(name, code, message):
    output = {"ok": False, "tool_name": name, "data": None, "error": {"code": code, "message": message}}
    ToolErrorEnvelope.model_validate(output)
    return output


def _unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("duplicate key")
        result[k] = v
    return result


def _reject_constant(_):
    raise ValueError("non-finite JSON constant")


def execute_tool(name: str, arguments: str | dict) -> dict:
    """Accept a JSON object string from LLM or a dict from Python; always return a JSON-safe envelope."""
    if not isinstance(name, str) or name not in TOOLS:
        return _error("unknown", "unknown_tool", "未注册的工具。")
    model, handler, _ = TOOLS[name]
    try:
        if isinstance(arguments, str):
            if len(arguments) > 8192:
                raise ValueError("too long")
            arguments = json.loads(arguments, object_pairs_hook=_unique_pairs, parse_constant=_reject_constant)
        if not isinstance(arguments, dict):
            raise ValueError("object required")
    except (ValueError, TypeError, RecursionError):
        return _error(name, "invalid_json", "工具参数必须为合法且不含重复键的JSON对象。")
    try:
        args = model.model_validate(arguments)
    except ValidationError as exc:
        # No echo of user/model-provided values, keys, or SDK payloads.
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        fields = {str(e["loc"][0]) for e in errors if e["loc"] and e["loc"][0] in model.model_fields}
        label = "、".join(sorted(fields)) or "参数结构"
        return _error(name, "invalid_arguments", f"{label} 不符合工具参数规范；请检查必填项、类型、取值范围及多余字段。")
    try:
        data = handler(args)
    except CalculatorError as exc:
        return _error(name, "calculation_error", str(exc))
    except Exception:
        # Keep filesystem paths, credentials, and underlying exception payloads out of tool responses.
        message = "教材检索失败，请检查现有知识库索引和Embedding运行环境。" if name == "knowledge_base_search" else "工具执行失败。"
        return _error(name, "tool_execution_error", message)
    # Output validation is distinct from handler failures. Do not leak data,
    # validation diagnostics or exception details to the model/client.
    try:
        output = {"ok": True, "tool_name": name, "data": data, "error": None}
        validate_tool_output(name, args, output)
        json.dumps(output, ensure_ascii=False, allow_nan=False)
    except Exception:
        return _error(name, "invalid_tool_result", "工具返回结果不符合输出规范。")
    return output
