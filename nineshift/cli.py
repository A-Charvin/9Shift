"""``nineshift`` command-line interface (typer)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import typer
import yaml

from nineshift import __version__
from nineshift.engine.executor import (
    WorkflowError,
    infer_only,
    load_workflow,
    run_workflow,
)
from nineshift.engine.schema import SchemaError

app = typer.Typer(
    add_completion=False,
    help="9Shift - offline-first visual data transformation.",
)
logger = logging.getLogger(__name__)


def _configure_logging() -> None:
    import os

    level_name = os.environ.get("LOG_LEVEL", "WARNING").upper()
    logging.basicConfig(
        level=getattr(logging, level_name, logging.WARNING),
        format="%(levelname)s %(name)s: %(message)s",
    )


def _parse_params(pairs: list[str]) -> dict[str, Any]:
    variables: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise typer.BadParameter(f"--param must be key=value, got {pair!r}")
        key, value = pair.split("=", 1)
        variables[key] = value
    return variables


def _load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise typer.BadParameter(f"{path} is not a valid workflow mapping")
    return data


@app.command()
def version() -> None:
    """Print the 9Shift version."""
    typer.echo(f"nineshift {__version__}")


@app.command()
def run(
    workflow: Path = typer.Argument(..., help="Path to the workflow YAML."),
    param: list[str] = typer.Option(
        [], "--param", "-p", help="Workflow variable as key=value (repeatable)."
    ),
    cache_dir: Path | None = typer.Option(
        None, "--cache-dir", help="Directory for node output cache."
    ),
    show_schema: bool = typer.Option(
        False, "--show-schema", help="Print the propagated output schemas and exit."
    ),
) -> None:
    """Execute a workflow file."""
    _configure_logging()
    data = _load(workflow)
    wf = load_workflow(data)
    variables = _parse_params(param)

    if show_schema:
        preview = infer_only(wf, variables)
        typer.echo(json.dumps(preview, indent=2))
        return

    try:
        exec_result = run_workflow(wf, variables=variables, cache_dir=cache_dir)
    except SchemaError as exc:
        _echo_error(exc)
        raise typer.Exit(code=1) from exc
    except WorkflowError as exc:
        typer.secho(f"Workflow error: {exc}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2) from exc

    ran = len(exec_result.ran)
    cached = len(exec_result.cached)
    typer.secho(
        f"Done. {ran} node(s) ran, {cached} cached.",
        fg=typer.colors.GREEN,
    )


@app.command(name="propagate")
def propagate(
    workflow: Path = typer.Argument(..., help="Path to the workflow YAML."),
    param: list[str] = typer.Option(
        [], "--param", "-p", help="Workflow variable as key=value (repeatable)."
    ),
) -> None:
    """Print schema propagation results as JSON (no execution)."""
    _configure_logging()
    data = _load(workflow)
    wf = load_workflow(data)
    result = infer_only(wf, _parse_params(param))
    typer.echo(json.dumps(result, indent=2))


@app.command(name="nodes")
def nodes() -> None:
    """List the registered node types and their parameter schemas."""
    from nineshift.engine.registry import all_schemas

    typer.echo(json.dumps(all_schemas(), indent=2))


@app.command(name="functions")
def functions_cmd() -> None:
    """List the registered functions and their signatures (the node surface)."""
    from nineshift.engine.functions import describe_functions

    typer.echo(json.dumps(describe_functions(), indent=2))


def _echo_error(exc: SchemaError) -> None:
    typer.secho(f"Error: {exc.message}", fg=typer.colors.RED, err=True)
    if exc.hint:
        typer.secho(f"  Hint: {exc.hint}", fg=typer.colors.YELLOW, err=True)


def main() -> None:  # pragma: no cover - entry point wrapper
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
