import ast
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
import tokenize
from typing import Final

ISINSTANCE_ARGUMENTS: Final = 2
PACKAGE: Final = Path("aster_futures_api")
VERBS: Final = frozenset(
    [
        "aclose",
        "cancel",
        "check",
        "close",
        "connect",
        "find",
        "floor",
        "get",
        "handle",
        "invalidate",
        "list",
        "load",
        "main",
        "measure",
        "normalize",
        "open",
        "parse",
        "place",
        "prepare",
        "print",
        "raise",
        "read",
        "receive",
        "record",
        "refresh",
        "report",
        "require",
        "resolve",
        "run",
        "select",
        "send",
        "set",
        "sign",
        "stream",
        "submit",
        "validate",
        "wait",
    ]
)
CLOCK_CALLS: Final = frozenset(
    {"now", "utcnow", "today", "time", "time_ns", "monotonic", "monotonic_ns", "perf_counter"}
)
SCHEMA_BASES: Final = frozenset({"BaseModel", "AsterModel", "Enum", "IntEnum", "StrEnum", "Exception", "AsterApiError"})
type Function = ast.FunctionDef | ast.AsyncFunctionDef


def check_function(node: Function) -> Iterator[str]:
    if node.name.startswith("__") or any(ast.unparse(item) == "property" for item in node.decorator_list):
        return
    verb = node.name.partition("_")[0]
    annotation = ast.unparse(node.returns) if node.returns else ""
    if verb not in VERBS:
        yield "function name"
    if (
        (verb == "get" and "None" in annotation)
        or (verb == "find" and "None" not in annotation)
        or (verb == "list" and not annotation.startswith("list["))
    ):
        yield "return contract"
    if node.returns is None:
        return
    for part in ast.walk(node.returns):
        if not isinstance(part, ast.Subscript):
            continue
        if ast.unparse(part.value) == "dict" or (
            ast.unparse(part.value) == "tuple" and "..." not in ast.unparse(part.slice)
        ):
            yield "unnamed result"


def check_constants(tree: ast.Module) -> Iterator[str]:
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and ast.unparse(statement.targets[0]) not in {"__all__", "log"}:
            yield "module state"
        if isinstance(statement, ast.AnnAssign) and (
            not ast.unparse(statement.target).isupper()
            or not ast.unparse(statement.annotation).startswith("Final")
            or isinstance(statement.value, ast.List | ast.Set | ast.Dict)
        ):
            yield "module constant"


def check_location(node: ast.AST, *, filename: str) -> Iterator[str]:
    if isinstance(node, ast.ClassDef) and filename != "schemas.py":
        bases = {ast.unparse(base).rsplit(".", 1)[-1] for base in node.bases}
        if SCHEMA_BASES.intersection(bases) or node.name.endswith("Error"):
            yield "schema ownership"
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and node.value.startswith("/fapi/")
        and not filename.endswith(("client.py", "transport.py"))
    ):
        yield "endpoint ownership"
    if (
        isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Name)
        and node.value.id == "http_client"
        and any(isinstance(target, ast.Attribute) and target.attr != "http_client" for target in node.targets)
    ):
        yield "HTTP client name"


def check_module(source: bytes, *, filename: str) -> Iterator[str]:
    tree = ast.parse(source, filename)
    if any(item.type == tokenize.COMMENT for item in tokenize.tokenize(BytesIO(source).readline)):
        yield "comment"
    yield from check_constants(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and ast.get_docstring(
            node
        ):
            yield "docstring"
        yield from check_location(node, filename=filename)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            yield from check_function(node)
        if isinstance(node, ast.Match):
            yield "match dispatch"
        if isinstance(node, ast.Call):
            yield from check_call(node, filename=filename)


def check_call(node: ast.Call, *, filename: str) -> Iterator[str]:
    name = ast.unparse(node.func)
    if filename == "schemas.py" and name.rsplit(".", 1)[-1] in CLOCK_CALLS:
        yield "schema clock"
    if name == "structlog.get_logger" and ast.unparse(node) != "structlog.get_logger(__name__)":
        yield "logger name"
    if name.endswith(".model_copy") and any(keyword.arg == "update" for keyword in node.keywords):
        yield "unchecked copy"
    if (
        name == "isinstance"
        and len(node.args) == ISINSTANCE_ARGUMENTS
        and ast.unparse(node.args[1]) in {"dict", "list", "tuple"}
    ):
        yield "raw payload check"
    if name.endswith(".run_in_executor") and node.args and ast.unparse(node.args[0]) == "None":
        yield "default executor"


def check_fixtures() -> None:
    fixtures = {
        "comment": "# explanation",
        "docstring": '"docstring"',
        "module state": "connections = {}",
        "module constant": "SIZES: Final = []",
        "schema ownership": "class OtherError(Exception): pass",
        "endpoint ownership": 'PATH: Final = "/fapi/v3/order"',
        "HTTP client name": "self.client = http_client",
        "function name": "def _helper(): pass",
        "return contract": "def get_symbol() -> str | None: pass",
        "unnamed result": "def read_price() -> tuple[str, int]: pass",
        "match dispatch": "match state:\n    case 0: pass",
        "schema clock": "time.time()",
        "logger name": "log = structlog.get_logger()",
        "unchecked copy": "reply.model_copy(update={})",
        "raw payload check": "isinstance(value, dict)",
        "default executor": "loop.run_in_executor(None, fun)",
    }
    for rule, source in fixtures.items():
        filename = "schemas.py" if rule == "schema clock" else "service.py"
        if rule not in check_module(source.encode(), filename=filename):
            raise RuntimeError(f"Rule missed its example for {rule}")


def check_layout(files: list[Path]) -> Iterator[str]:
    for path in files:
        if path.name in {"errors.py", "types.py", "enums.py", "models.py", "utils.py", "helpers.py", "adapters.py"}:
            yield f"{path} needs a specific owning module"
        if path.name != "__init__.py" and not path.read_text().strip():
            yield f"{path} is empty"
    for folder in {path.parent for path in files} - {PACKAGE, PACKAGE / "infrastructure"}:
        note = folder / f"{folder.name}.md"
        if not note.is_file() or not note.read_text().strip():
            yield f"{note} must describe the package"


def main() -> None:
    check_fixtures()
    files = sorted(PACKAGE.rglob("*.py"))
    if not files:
        raise SystemExit("Run from the backend directory")
    problems = [
        f"{path} violates {problem}"
        for path in files
        for problem in check_module(path.read_bytes(), filename=path.name)
    ]
    problems.extend(check_layout(files))
    if problems:
        raise SystemExit("\n".join(problems))


if __name__ == "__main__":
    main()
