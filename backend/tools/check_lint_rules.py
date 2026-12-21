from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from typing import Final

TYPE_ERRORS: Final = """
import random
from typing import cast
from incomplete import sometimes

class Parent:
    def get_number(self) -> int:
        return 1

class Child(Parent):
    def get_number(self) -> int:
        return 2

class Partial:
    if random.random() > 0.5:
        enabled = True

def refuse_incorrect_type(value: bytes) -> None:
    if value[0] != b"x":
        raise ValueError(value)

def read_missing(names: list) -> str:
    if random.random() > 0.5:
        text = str(Partial.enabled)
    return text

def get_text(value: int) -> str:
    return cast(str, value)

def read_ignored() -> int:
    return unknown  # ty: ignore

def get_extra_ignore() -> int:
    return 1  # ty: ignore[invalid-explicit-return]
"""


def read_errors(command: list[str], *, source: str | None = None) -> str:
    executable = Path(sys.executable).parent / command[0]
    completed = subprocess.run(
        [executable, *command[1:]],
        text=True,
        capture_output=True,
        check=False,
        input=source,
    )
    if completed.returncode != 1:
        raise SystemExit(f"Expected validation failures from {executable.name}. {completed.stderr}")
    return completed.stdout


def main() -> None:
    config = tomllib.loads(Path("pyproject.toml").read_text())["tool"]
    banned = config["ruff"]["lint"]["flake8-tidy-imports"]["banned-api"]
    source = "".join(
        f"from {package} import {name}\n" if package else f"import {name}\n"
        for package, _, name in (key.rpartition(".") for key in banned)
    )
    findings = read_errors(["ruff", "check", "--output-format=concise", "-"], source=source)
    matched = set(re.findall(r"TID251 .([^ ]+). is banned", findings))
    if missing := banned.keys() - matched:
        raise SystemExit(f"Ruff missed {sorted(missing)}")
    expected = {name for name, level in config["ty"]["rules"].items() if level == "error"}
    with TemporaryDirectory(dir=Path.cwd()) as temp:
        folder = Path(temp)
        (folder / "incomplete.py").write_text("import random\nif random.random() > 0.5:\n    sometimes='yes'\n")
        example = folder / "sample.py"
        example.write_text(TYPE_ERRORS)
        errors = read_errors(
            ["ty", "check", "--output-format=concise", "--extra-search-path", str(folder), str(example)]
        )
    if missing := expected - set(re.findall(r"error\[([a-z-]+)\]", errors)):
        raise SystemExit(f"ty missed {sorted(missing)}")


if __name__ == "__main__":
    main()
