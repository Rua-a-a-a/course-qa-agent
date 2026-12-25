"""Bounded arithmetic AST interpreter; never executes Python source."""
import ast
import math
import operator
import unicodedata
from .models import CalculatorArgs

MAX_MAGNITUDE = 10**100
MAX_EXPONENT = 100
MAX_NODES = 64
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
       ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
       ast.Pow: operator.pow}
UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


class CalculatorError(ValueError):
    pass


def bounded(value):
    if type(value) not in (int, float):
        raise CalculatorError("只支持实数算术运算。")
    if (type(value) is float and not math.isfinite(value)) or abs(value) > MAX_MAGNITUDE:
        raise CalculatorError("数值超出计算器允许的范围。")
    return value


def evaluate(node):
    if isinstance(node, ast.Constant):
        return bounded(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY:
        return bounded(UNARY[type(node.op)](evaluate(node.operand)))
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        a, b = evaluate(node.left), evaluate(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > MAX_EXPONENT or (abs(a) > 1 and b > 0 and b * math.log10(abs(a)) > 100.0000000001)):
            raise CalculatorError("幂运算超出允许范围。")
        try:
            return bounded(OPS[type(node.op)](a, b))
        except ZeroDivisionError:
            raise CalculatorError("除数不能为零。") from None
        except OverflowError:
            raise CalculatorError("数值超出计算器允许的范围。") from None
    raise CalculatorError("仅支持数字、括号及 +、-、*、/、//、%、** 算术运算。")


def calculate(args: CalculatorArgs) -> dict:
    expr = unicodedata.normalize("NFKC", args.expression).translate(str.maketrans({"×":"*", "÷":"/", "−":"-", "^":"**"})).strip()
    # Reject names, calls, comments, indexing, containers, complex literals, etc.
    if not expr or len(expr) > 256 or any(c not in "0123456789.eE+-*/%() \t" for c in expr):
        raise CalculatorError("表达式含不支持的字符或为空。")
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        raise CalculatorError("算术表达式格式错误。") from None
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise CalculatorError("算术表达式过于复杂。")
    result = evaluate(tree.body)
    return {"expression": args.expression, "normalized_expression": expr, "result": result,
            "note": "整数结果为精确整数；浮点结果受Python浮点精度限制。"}
