# Repository- und Datenstruktur

Diese Struktur trennt Programmcode, Tests, Beispiele, Dokumentation und Daten nach
ihrer Funktion. Dadurch ist sofort sichtbar, welche Dateien autoritative Quellen,
abgeleitete Ergebnisse oder reine Release-Artefakte sind.

## Verzeichnisübersicht

```text
analyzer.py
tenk_analyzer/
  cli.py
  paths.py
  artifacts/
  mda/
  sec/
  pd/
  demo/
tests/
  artifacts/
  mda/
  sec/
  pd/
  demo/
examples/
  mda_analysis/
  pd_model/
  probability_demo/
data/
  catalog/
  raw/
  reference/
  processed/
  training/
  releases/
models/
  pd/
docs/
  architecture/
  guides/
  model-cards/
  releases/
```

`analyzer.py` ist der zentrale Einstieg und benötigt keine Paketinstallation. Der
gleichwertige Modulaufruf lautet `python3 -m tenk_analyzer`. Die eigentliche Logik
liegt im importierbaren Paket:

- `tenk_analyzer/mda/`: 10-K-Konfiguration, Streaming-Reader, portable
  JSONL-Konvertierung in getrennten Core-/Manifest-/Konvertierungs-/Prüfmodulen,
  Einzelfiling-Textmerkmale und ein strikt optionaler OpenAI-Responses-Rand;
- `tenk_analyzer/sec/`: getrennte Module für Ereignisschema, Extraktion,
  Validierung, Dokumentbundles und CLI; `default_events.py` bleibt eine kleine
  kompatible Fassade;
- `tenk_analyzer/pd/`: gepinnter Datendownload, Trainingsdatei, Merkmale,
  Modelltraining, vereinfachte Anfrage-Normalisierung und Scoring;
- `tenk_analyzer/artifacts/`: streamendes Teilen, Hash-Prüfen und
  Zusammensetzen großer Release-Dateien;
- `tenk_analyzer/demo/`: ausschließlich synthetische Legacy-Fixtures.

Große Verantwortungsblöcke sind zusätzlich sichtbar getrennt:

- `mda/openai_contract.py` enthält nur den leicht austauschbaren Luna-Vertrag;
  `openai_responses.py` übernimmt Secrets, Transport und lokale Belegprüfung.
- `pd/training_file_schema.py` enthält Format, Provenienz und Manifestregeln;
  `training_file.py` übernimmt deterministisches Streaming und CLI.

Alle Python-Module bleiben dadurch unter 800 Zeilen. Die früheren Importstellen
bleiben als kompatible Fassaden oder Re-Exports erhalten.

## Einheitliche Befehle

Die zweistufige Befehlsgruppe steht immer unmittelbar hinter `analyzer.py`:

```bash
python3 analyzer.py --help
python3 analyzer.py pd score --help
python3 analyzer.py sec events --help
python3 analyzer.py 10k analyze --help
```

Die wichtigsten Zuordnungen sind:

| Aufgabe | Befehl |
|---|---|
| Altes Datenlayout zunächst nur prüfen | `python3 analyzer.py layout migrate-data` |
| Konfliktfreie Datenmigration anwenden | `python3 analyzer.py layout migrate-data --apply` |
| Einfaches Apple-Beispiel bewerten | `python3 analyzer.py pd score examples/pd_model/apple_2024_simple_request.json --human` |
| Große Datei in Release-Teile zerlegen | `python3 analyzer.py files split QUELLE ZIELORDNER` |
| Release-Teile prüfen | `python3 analyzer.py files verify MANIFEST.parts.json` |
| Release-Teile zusammensetzen | `python3 analyzer.py files join MANIFEST.parts.json AUSGABE` |
| PD-Trainingsdatei prüfen | `python3 analyzer.py pd training-file verify data/training/pd/bankruptcy_pd_training_v1.jsonl.gz` |
| PD-Modell trainieren | `python3 analyzer.py pd train --training-file data/training/pd/bankruptcy_pd_training_v1.jsonl.gz --output models/pd/american_listed_bankruptcy_pd12m_v1.json` |
| Gepinnte Autoren-CSV laden | `python3 analyzer.py pd download` |
| 10-K-Rohdaten konvertieren | `python3 analyzer.py 10k portable convert --sources A B --verify-after` |
| Portables 10-K-Bundle prüfen | `python3 analyzer.py 10k portable verify data/processed/10k/portable_full/manifest.json` |
| Reales Apple-MD&A offline analysieren | `python3 analyzer.py 10k analyze examples/mda_analysis/apple_2024_request.json --human` |
| Fiktives MD&A offline analysieren | `python3 analyzer.py 10k analyze examples/mda_analysis/fictional_layered_request.json --human` |
| SEC-Kandidaten extrahieren | `python3 analyzer.py sec events extract` |
| SEC-Kandidaten prüfen | `python3 analyzer.py sec events verify` |
| Synthetische Legacy-Demo | `python3 analyzer.py demo probability examples/probability_demo/apple_demo_request.json --human` |

Die Gruppe `10k portable` kennt die Operationen `convert` und `verify`. Die drei
`files`-Befehle arbeiten streamend, pinnen jeden Teil sowie die Gesamtdatei per
SHA-256 und sind für GitHub-Release-Assets gedacht, nicht für große Git-Commits.

## Datenklassen

`data/catalog/assets.json` ist das maschinenlesbare Verzeichnis der externen Assets.
Es pinnt Downloadadresse, Zielpfad, Größe und Hash, ohne große Dateien in Git zu
duplizieren. Eine menschenlesbare Kurzfassung steht in
[`../../data/README.md`](../../data/README.md).

### `data/raw`

Unveränderte, lokal beschaffte Quelldateien. Große Rohdaten bleiben aus Git
ausgeschlossen.

```text
data/raw/10k/zenodo-17121948/firm_years.json
data/raw/10k/zenodo-17121948/firm_years_labels.json
data/raw/sec/2026-08-07/sec_submissions_2026-08-07.zip
data/raw/pd/american-bankruptcy-v1/american_bankruptcy_dataset.csv
```

### `data/reference`

Kleine autoritative Referenzen, deren Originalbytes und Lizenzbedingungen erhalten
bleiben:

```text
data/reference/aaer/aaer_mark5.csv
data/reference/loughran_mcdonald/Loughran-McDonald_MasterDictionary_1993-2025.csv
```

### `data/processed`

Deterministisch abgeleitete Daten, die aus den Roh- oder Referenzquellen erneut
erzeugt werden können:

```text
data/processed/10k/portable_full/
data/processed/sec/credit_events/2026-08-07/
data/processed/sec/credit_event_documents/2026-08-07/
```

### `data/training`

Zielbezogene, direkt trainierbare Datensätze. Das Insolvenzmodell verwendet genau
eine konsolidierte Datei:

```text
data/training/pd/bankruptcy_pd_training_v1.jsonl.gz
data/training/pd/bankruptcy_pd_training_v1.jsonl.gz.sha256
```

Diese Datei gehört nur zum Chapter-7/11-Insolvenz-Target. AAER-Labels,
SEC-Ereigniskandidaten und das Loughran-McDonald-Wörterbuch werden nicht zu einer
Universal-Trainingsdatei vermischt.

### `data/releases`

Lokaler Ablageort für heruntergeladene oder neu gebaute Release-Pakete und ihre
Prüfsummen. Release-ZIPs sind keine Trainings- oder Rohdaten. Große ZIPs bleiben aus
Git ausgeschlossen; kleine `.sha256`-Sidecars dürfen versionsbezogen eingecheckt
werden.

## Modelle, Beispiele und Tests

Das unveränderte Modellartefakt liegt unter
`models/pd/american_listed_bankruptcy_pd12m_v1.json`; seine Sidecar-Datei pinnt die
Bytes. Reale Demonstrationseingaben und fiktionale Erwartungswertfälle der PD liegen
unter `examples/pd_model/`. Das echte Apple-FY2024-MD&A, drei fiktionale
Textprofile, ein Offline-LLM-Fixture und gepinnte Textwerte liegen getrennt unter
`examples/mda_analysis/`. Die alte synthetische Schnittstellendemo befindet sich
sichtbar getrennt unter `examples/probability_demo/`.

Die MD&A-Einzelfilinganalyse liefert derzeit absolute Merkmale A–D sowie ergänzende
Satzstruktur- und Themensignale. Relative Merkmale E und Metadaten F gehören zu
einem späteren korpusweiten Datenpfad und sind im aktuellen Befehl nicht enthalten.

Alle Tests lassen sich vom Repository-Root aus starten:

```bash
python3 -m unittest discover -s tests -v
```

Gezielte Läufe verwenden den Themenordner, beispielsweise:

```bash
python3 -m unittest discover -s tests/pd -v
python3 -m unittest discover -s tests/mda -v
python3 -m unittest discover -s tests/sec -v
python3 -m unittest discover -s tests/demo -v
```

## Migration vom früheren Root-Layout

Die Migration kann vorab gefahrlos als Plan ausgegeben werden:

```bash
python3 analyzer.py layout migrate-data
```

Erst `--apply` führt die bekannten Verschiebungen aus:

```bash
python3 analyzer.py layout migrate-data --apply
```

Das Werkzeug verwendet Umbenennungen statt Kopien, überschreibt keine Ziele und
meldet Quell-/Zielkonflikte mit Exitcode `2`. Dadurch werden weder das 1,56-GB-
SEC-Archiv noch die rund 5,6 GB Zenodo-Rohdaten dupliziert.

| Früher | Aktuell |
|---|---|
| `pd_score.py ...` | `analyzer.py pd score ...` |
| `pd_train.py ...` | `analyzer.py pd train ...` |
| `pd_training_file.py ...` | `analyzer.py pd training-file ...` |
| `download_pd_data.py ...` | `analyzer.py pd download ...` |
| `convert_data.py ...` | `analyzer.py 10k portable ...` |
| `build_default_events.py ...` | `analyzer.py sec events ...` |
| `probability_demo.py ...` | `analyzer.py demo probability ...` |
| `data/firm_years.json` | `data/raw/10k/zenodo-17121948/firm_years.json` |
| `data/sec_submissions_2026-08-07.zip` | `data/raw/sec/2026-08-07/sec_submissions_2026-08-07.zip` |
| `data/portable_full/` | `data/processed/10k/portable_full/` |
| `data/sec_credit_events_2026-08-07/` | `data/processed/sec/credit_events/2026-08-07/` |
| `data/sec_credit_event_documents_2026-08-07/` | `data/processed/sec/credit_event_documents/2026-08-07/` |
| `data/bankruptcy_pd_training_v1.jsonl.gz` | `data/training/pd/bankruptcy_pd_training_v1.jsonl.gz` |
| `models/american_listed_bankruptcy_pd12m_v1.json` | `models/pd/american_listed_bankruptcy_pd12m_v1.json` |
| Root-Testdateien | `tests/{mda,pd,sec,demo}/` |
| Root-Anleitungen | `docs/guides/` und `docs/model-cards/` |

Explizit angegebene Ein- und Ausgabepfade können weiterhin außerhalb dieser
Konvention liegen. Die Standardpfade werden zentral in `tenk_analyzer/paths.py`
definiert. Für ein vollständig verschobenes Offline-Verzeichnis kann
`TENK_ANALYZER_HOME` auf dessen Root gesetzt werden.

## Historische Releases

Veröffentlichte ZIPs und ihre Hashes werden nicht nachträglich an diese Struktur
angepasst. Insbesondere `data-2026-08-07`, `pd-model-v1.0.0` und
`pd-model-v1.1.0` behalten ihr damaliges internes Layout und ihre eingebetteten
Befehle. Die Dateien unter `docs/releases/` dokumentieren genau diesen historischen
Stand. Eine künftige Paketversion mit neuem Layout benötigt einen neuen Tag, neue
Assets und neue Hashes.

Das aktuelle Layout wird im Release `v1.4.0` als kleine Projekt-ZIP mit
PD-Trainingsdatei und als große Offline-ZIP mit portablem 10-K-Bundle verteilt.
Beide Archive besitzen eigene SHA-256-Sidecars. Der Branch
`agent/reorganize-project` / PR #4 bleibt bis zum gesondert freigegebenen Merge die
Entwicklungsquelle; `main` ist vorher nicht als aktuell vorauszusetzen. Historische
Release-Assets werden nicht verändert. Ihr dokumentierter Stand bleibt unter
[`../releases/mda-analysis-v1.0.0.de.md`](../releases/mda-analysis-v1.0.0.de.md).
