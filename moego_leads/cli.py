"""Command line for discover, verify, extract, enrich, score, and export."""

from __future__ import annotations

import logging

import typer
from rich.console import Console

from moego_leads.config import Config
from moego_leads.discover.runner import discover as discover_leads
from moego_leads.enrich.runner import enrich as enrich_leads
from moego_leads.export.writers import export_leads
from moego_leads.extract.runner import extract as extract_leads
from moego_leads.logging_setup import setup_logging
from moego_leads.score.runner import score as score_leads
from moego_leads.verify.runner import verify as verify_leads

app = typer.Typer(no_args_is_help=True, add_completion=False)
console = Console()
logger = logging.getLogger(__name__)


def _states(value: str) -> list[str]:
    return [part.strip().upper() for part in value.split(",") if part.strip()]


def _sources(value: str) -> list[str]:
    return [part.strip().lower() for part in value.split(",") if part.strip()]


def _formats(value: str) -> list[str]:
    return [part.strip().lower() for part in value.split(",") if part.strip()]


@app.command()
def discover(
    states: str = typer.Option("", "--states", help="State codes for search queries, e.g. TX,FL,CA."),
    sources: str = typer.Option(
        "seeds,commoncrawl,search,reverse",
        "--sources",
        help="Comma-separated: seeds, commoncrawl, search, reverse.",
    ),
) -> None:
    """Find candidate MoeGo booking pages."""
    setup_logging()
    stats = discover_leads(Config.load(), _states(states), _sources(sources))
    console.print(stats)


@app.command()
def verify(
    limit: int = typer.Option(200, help="Maximum pages to open this run."),
    force: bool = typer.Option(False, "--force", help="Open pages even if they were checked recently."),
) -> None:
    """Open booking pages in a browser and save the public JSON they load."""
    setup_logging()
    stats = verify_leads(Config.load(), limit=limit, force=force)
    console.print(stats)


@app.command()
def extract(
    limit: int = typer.Option(0, help="Maximum active snapshots to read. 0 means all."),
) -> None:
    """Parse saved booking JSON into business profiles."""
    setup_logging()
    stats = extract_leads(Config.load(), limit=limit)
    console.print(stats)


@app.command()
def enrich(
    limit: int = typer.Option(0, help="Maximum businesses to enrich. 0 means all."),
    force: bool = typer.Option(False, "--force", help="Fetch sites again even if they were enriched recently."),
) -> None:
    """Fill gaps from each business's public website or a search API."""
    setup_logging()
    stats = enrich_leads(Config.load(), limit=limit, force=force)
    console.print(stats)


@app.command()
def score() -> None:
    """Compute lead scores and pitch notes."""
    setup_logging()
    stats = score_leads(Config.load())
    console.print(stats)


@app.command()
def export(
    format: str = typer.Option("csv,xlsx", "--format", help="csv, xlsx, or both."),
) -> None:
    """Write leads.csv and leads.xlsx. Do-not-contact rows are left out."""
    setup_logging()
    stats = export_leads(Config.load(), _formats(format))
    console.print(stats)


@app.command("run-all")
def run_all(
    states: str = typer.Option("", "--states"),
    limit: int = typer.Option(200, help="Page limit passed to verify."),
    force: bool = typer.Option(False, "--force"),
    format: str = typer.Option("csv,xlsx", "--format"),
) -> None:
    """Run discover, verify, extract, enrich, score, and export."""
    setup_logging()
    config = Config.load()
    console.print(discover_leads(config, _states(states), ["seeds", "commoncrawl", "search", "reverse"]))
    console.print(verify_leads(config, limit=limit, force=force))
    console.print(extract_leads(config, limit=0))
    console.print(enrich_leads(config, limit=0, force=force))
    console.print(score_leads(config))
    console.print(export_leads(config, _formats(format)))


if __name__ == "__main__":
    app()
