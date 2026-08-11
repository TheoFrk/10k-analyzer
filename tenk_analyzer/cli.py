"""Small dispatcher for all offline project commands."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence


Command = Callable[[list[str] | None], int]


def _routes() -> dict[tuple[str, str], tuple[Command, str]]:
    from .artifacts import chunks
    from . import layout
    from .demo import probability
    from .mda import analysis, config, portable, reader
    from .pd import download_data, score, train, training_file
    from .sec import default_events

    return {
        ("layout", "migrate-data"): (
            layout.main,
            "alte lokale Daten ohne Kopien in die neue Struktur verschieben",
        ),
        ("files", "split"): (chunks.split_main, "große Datei in geprüfte Teile zerlegen"),
        ("files", "verify"): (chunks.verify_main, "Dateiteile gegen ihr Manifest prüfen"),
        ("files", "join"): (chunks.join_main, "geprüfte Dateiteile zusammensetzen"),
        ("10k", "config"): (config.main, "Pfade prüfen und Pipeline-Konfiguration anzeigen"),
        ("10k", "inspect"): (reader.main, "eine Roh-JSON-Datei streamend inspizieren"),
        ("10k", "analyze"): (
            analysis.main,
            "ein MD&A deterministisch und optional mit LLM-Evidenz analysieren",
        ),
        ("10k", "portable"): (
            portable.main,
            "portable 10-K-Daten konvertieren oder prüfen",
        ),
        ("sec", "events"): (default_events.main, "SEC-Kreditereignisbundles bauen oder prüfen"),
        ("pd", "download"): (download_data.main, "gepinnten PD-Rohdatensatz laden"),
        ("pd", "training-file"): (training_file.main, "PD-Trainingsdatei bauen oder prüfen"),
        ("pd", "train"): (train.main, "kalibriertes Insolvenzmodell trainieren"),
        ("pd", "score"): (score.main, "12M-Insolvenz-PD berechnen und erklären"),
        ("demo", "probability"): (probability.main, "synthetische Wahrscheinlichkeitsdemo ausführen"),
    }


def _help(routes: dict[tuple[str, str], tuple[Command, str]]) -> str:
    lines = [
        "10-K Analyzer – einheitlicher Offline-Einstieg",
        "",
        "Aufruf:",
        "  python3 analyzer.py <bereich> <befehl> [argumente]",
        "  python3 -m tenk_analyzer <bereich> <befehl> [argumente]",
        "",
        "Befehle:",
    ]
    width = max(len(" ".join(key)) for key in routes)
    for key, (_, description) in routes.items():
        name = " ".join(key)
        lines.append(f"  {name:<{width}}  {description}")
    lines.extend(
        [
            "",
            "Details zu einem Befehl:",
            "  python3 analyzer.py pd score --help",
        ]
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """Dispatch two-level commands without changing their established arguments."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    routes = _routes()
    if not arguments or arguments in (["-h"], ["--help"]):
        sys.stdout.write(_help(routes))
        return 0
    if len(arguments) < 2:
        sys.stderr.write("Bereich und Befehl fehlen oder sind unvollständig.\n\n")
        sys.stderr.write(_help(routes))
        return 2
    key = (arguments[0], arguments[1])
    route = routes.get(key)
    if route is None:
        sys.stderr.write(f"Unbekannter Befehl: {' '.join(key)}\n\n")
        sys.stderr.write(_help(routes))
        return 2
    command, _ = route
    return command(arguments[2:])
