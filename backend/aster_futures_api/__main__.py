from importlib.util import find_spec

lazy from aster_futures_api.cli import run_command_line


def main() -> None:
    if find_spec("typer") is None or find_spec("uvloop") is None:
        raise SystemExit("Install aster-futures-api[cli] to use the aster command.")
    run_command_line()


if __name__ == "__main__":
    main()
