# 10-K MD&A Early-Warning Screening

Offline nutzbare Werkzeuge und geprüfte Datenpakete für ein textbasiertes
Frühwarn-Screening von 10-K-MD&A-Abschnitten. Das Repository enthält außerdem einen
separaten, nachvollziehbaren Datenpfad für Insolvenz- und Kreditereignisse aus
SEC-8-K-Meldungen.

> **Wichtiger Status:** Die SEC-Ereignisse sind derzeit **ungeprüfte Kandidaten**,
> keine fertigen Ausfalllabels und noch kein kalibriertes Modell für eine
> Insolvenz- oder Zahlungsausfallwahrscheinlichkeit. `Item 2.04` kann zum Beispiel
> auch Covenant-, Beschleunigungs- oder strittige Trigger enthalten. Vor einem
> produktiven Kreditentscheid sind fachliche Prüfung, saubere Default-Definition,
> zeitgerechter Train/Test-Split und Kalibrierung erforderlich.

## Was ist enthalten?

- Verlustfreie Konvertierung der rund 5,6 GB großen Zenodo-JSON-Quellen in 98
  portable, deterministische `jsonl.gz`-Shards.
- Option `--json-only`, falls nur `firm_years.json` verarbeitet werden soll.
- Offline-Extraktion relevanter SEC-8-K-Ereigniskandidaten aus einem festen
  SEC-Bulk-Snapshot, ohne EDGAR-Zugriff auf dem Bankrechner.
- Gespiegelte SEC-Belegdokumente für 1.673 Kandidatenmeldungen.
- Standardbibliothek-only Python-Code; keine Installation externer Pakete nötig.
- 21 Unit- und Integrationstests mit synthetischen Fällen, Manipulationsprüfungen
  und fest hinterlegten Erwartungswerten der realen Bundles.

Die beiden Zielgrößen bleiben bewusst getrennt:

1. **AAER-/Fraud-Screening:** Die Zenodo-AAER-Daten dienen als Labels für bekannte
   Bilanzierungs-/Enforcement-Auffälligkeiten.
2. **Insolvenz-/Zahlungsausfallwahrscheinlichkeit:** Dafür reichen AAER-Labels nicht.
   Die SEC-Daten liefern prüfbare Ereigniskandidaten und Belege; erst nach Review und
   Labeldefinition kann daraus ein separates Probability-of-Default-Modell entstehen.

## Downloads

Alle großen Dateien liegen im GitHub-Release
[`data-2026-08-07`](https://github.com/TheoFrk/10k-analyzer/releases/tag/data-2026-08-07),
damit das Git-Repository klein und schnell klonbar bleibt.

| Datei | Größe | Einsatz |
|---|---:|---|
| [`bank_transfer_full_offline_2026-08-07.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/data-2026-08-07/bank_transfer_full_offline_2026-08-07.zip) | ca. 1,35 GB | Für dieses akademische Forschungsprojekt auf dem Bankrechner: Code, Tests, AAER-Daten, Loughran-McDonald-Wörterbuch, 98 portable 10-K-Shards und SEC-Ereignis-/Dokumentbundles |
| [`bank_transfer_default_events_2026-08-07.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/data-2026-08-07/bank_transfer_default_events_2026-08-07.zip) | ca. 14,8 MB | Nur SEC-Kreditereigniskandidaten, Belege, Prüfer und Tests |
| [`sec_submissions_2026-08-07.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/data-2026-08-07/sec_submissions_2026-08-07.zip) | 1.556.242.184 Bytes | Vollständiger, unveränderter SEC-Submissions-Snapshot zur Reproduktion |

Zu jeder Datei gibt es im Release eine gleichnamige `.sha256`-Datei.

Die ursprünglichen 5-GB-/716-MB-JSON-Dateien werden nicht nochmals auf GitHub
gespiegelt. Sie sind direkt im
[`10k-fraud-detection`-Datensatz auf Zenodo](https://doi.org/10.5281/zenodo.17121948)
verfügbar:

- [`firm_years.json`](https://zenodo.org/records/17121948/files/firm_years.json?download=1)
- [`firm_years_labels.json`](https://zenodo.org/records/17121948/files/firm_years_labels.json?download=1)

## Schnellstart auf dem Bankrechner

Voraussetzung ist Python 3.10 oder neuer. Für die Offline-Prüfung ist weder Internet
noch eine SEC-API erforderlich.

### 1. Hash prüfen und entpacken (Windows/PowerShell)

```powershell
Get-FileHash .\bank_transfer_full_offline_2026-08-07.zip -Algorithm SHA256
Get-Content .\bank_transfer_full_offline_2026-08-07.zip.sha256
```

Die beiden Hexwerte müssen exakt übereinstimmen. Danach:

```powershell
Expand-Archive .\bank_transfer_full_offline_2026-08-07.zip .\10k-analyzer
Set-Location .\10k-analyzer
```

### 2. Tests und Integrität ausführen

```powershell
py -3 -m unittest -v test_build_default_events.py
py -3 .\build_default_events.py verify --bundle .\data\sec_credit_events_2026-08-07
py -3 .\build_default_events.py verify-documents --bundle .\data\sec_credit_event_documents_2026-08-07
```

Im vollständigen Paket werden ohne den optionalen 1,3-GB-Inhaltstest 21 Tests
ausgeführt; erwartet wird `OK (skipped=1)`. Übersprungen wird nur der bewusst
deaktivierte Vollhash-Test.

Für den optionalen vollständigen Inhalts- und Hash-Test aller 98 Shards:

```powershell
py -3 .\convert_data.py verify .\data\portable_full\manifest.json
```

Das äquivalente Unittest-Ziel kann bei Bedarf mit `FULL_DATA_TESTS=1` aktiviert
werden; beide Wege nacheinander auszuführen würde denselben 1,3-GB-Scan doppeln.

Beim kleinen Default-Paket lautet die Erwartung `OK (skipped=3)`.

## Roh-JSON lokal konvertieren

Wenn die Zenodo-Dateien bereits auf einem privaten Rechner vorhanden sind, müssen sie
nicht erneut auf dem Bankrechner heruntergeladen werden.

Beide Quellen A und B konvertieren:

```bash
python3 convert_data.py convert \
  --sources A B \
  --firm-years data/firm_years.json \
  --firm-years-labels data/firm_years_labels.json \
  --output-dir data/portable_full \
  --verify-after
```

Nur mit der großen Haupt-JSON arbeiten:

```bash
python3 convert_data.py convert \
  --json-only \
  --firm-years data/firm_years.json \
  --output-dir data/portable_json_only \
  --verify-after
```

Die Konvertierung streamt die Eingabe und lädt nicht die komplette Datei in den
Arbeitsspeicher. Ein abgebrochener Lauf kann mit `--resume` fortgesetzt werden.

## SEC-Ereignisse offline reproduzieren

Mit dem Release-Asset `sec_submissions_2026-08-07.zip` und dem portablen A-Bundle:

```bash
python3 build_default_events.py extract \
  --archive data/sec_submissions_2026-08-07.zip \
  --portable-dir data/portable_full \
  --source-scope A \
  --output-dir data/sec_credit_events_2026-08-07 \
  --snapshot-date 2026-08-07

python3 build_default_events.py verify \
  --bundle data/sec_credit_events_2026-08-07 \
  --archive data/sec_submissions_2026-08-07.zip
```

## Feste Erwartungswerte der realen Daten

| Prüfung | Erwartungswert |
|---|---:|
| Portable 10-K-Objekte | 94.967 |
| Shards | 98 |
| Quelle A / B | 84.203 / 10.764 Objekte |
| SEC-Unternehmen mit Coverage | 5.169 |
| Ereigniskandidaten | 1.779 für 810 Unternehmen |
| Item 1.03 | 336 |
| Item 2.04 | 1.280 |
| historisches Item 3 vor 23.08.2004 | 163 |
| gespiegelte SEC-Belegdokumente | 1.673 |
| davon Primärdokumente / Fallbacks | 1.553 / 120 |

Die Tests prüfen zusätzlich unter anderem:

- exakte Item-Token statt fehleranfälliger Teilstring-Suche;
- den historischen SEC-Stichtag 23.08.2004;
- getrennte Zeilen, wenn eine Meldung Item 1.03 und 2.04 enthält;
- Pfadmanipulationen und inkonsistente Datumsfelder;
- manipulierte, anschließend neu gehashte CSV-/Manifest-Dateien;
- deterministische Ausgabe eines synthetischen Zwei-Unternehmen-End-to-End-Falls;
- Dateigrößen, SHA-256-Werte und Inhalte der realen Ereignis-/Dokumentbundles.

## Verständliche Interpretation des Outputs

`data/sec_credit_events_2026-08-07/sec_credit_event_candidates.csv` enthält pro
Kandidatenmeldung unter anderem:

| Feld | Bedeutung |
|---|---|
| `item_code` | `1.03` = Insolvenz/Receivership-Kandidat; `2.04` = Trigger einer wesentlichen finanziellen Verpflichtung; `3` = historischer Insolvenz-Kandidat |
| `event_kind` | maschinenlesbare, ausgeschriebene Ereignisart |
| `candidate_event_date` | nachvollziehbar gewähltes Berichts- oder Filing-Datum |
| `report_date_quality` | Hinweis auf fehlendes, zukünftiges oder ungewöhnlich altes Berichtsdatum |
| `review_status` | derzeit immer `unreviewed` |
| `event_qualifies` | absichtlich leer, bis ein Mensch den Fall nach der festgelegten Default-Definition geprüft hat |
| `primary_document_url` | im Candidate-Datensatz angegebener SEC-Primärbeleg; das tatsächlich gespiegelte Offline-Dokument wird belastbar über `(cik, accession_number)` mit `document_index.csv` verbunden |

Eine Zeile bedeutet daher: **„Hier gibt es prüfbare Evidenz für ein mögliches
Kreditereignis“**, nicht: **„Das Unternehmen ist sicher ausgefallen“**.

Ein späteres PD-Modell sollte für jeden Score mindestens Wahrscheinlichkeit in Prozent,
Risikoklasse, Prognosehorizont, Modell-/Datenversion, wichtigste Einflussfaktoren,
Datenabdeckung und Kalibrierungsgüte ausgeben. Diese Wahrscheinlichkeitsausgabe ist
noch nicht Bestandteil des aktuellen Standes.

## Projektstruktur

```text
config.py                       zentrale, geprüfte Konfiguration
data_reader.py                  Streaming-Reader und Textnormalisierung
convert_data.py                 JSON -> portable gzip-JSONL-Shards
build_default_events.py         SEC-Kandidaten extrahieren und prüfen
test_build_default_events.py    Unit-, Integrations- und Realdatentests
data/sec_credit_events_*/       kompakte Kandidaten- und Coverage-Daten
data/sec_credit_event_documents_*/  Offline-Belege und Index
BANK_TRANSFER_README_DE.md       kurze Anleitung für den Datentransfer
THIRD_PARTY_NOTICES.md           Datenquellen, Attribution und Lizenzhinweise
```

CIK und SEC-Aktenzeichen in Excel ausdrücklich als **Text** importieren. Andernfalls
kann Excel führende Nullen entfernen oder Aktenzeichen als Datum umformatieren.

## Datenquellen und Nutzung

Die Zenodo-Daten stehen laut Datensatz-Metadaten unter CC BY 4.0; Attribution und
Änderungshinweis stehen in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Dieses
Repository ist ein akademisches Forschungsprojekt. Das enthaltene
Loughran-McDonald-Wörterbuch darf laut offizieller Notre-Dame-Seite für akademische
Forschung genutzt werden; eine spätere kommerzielle Nutzung muss separat mit den
Herausgebern lizenziert werden.

Der Speicherort auf einem Bankrechner ändert den Forschungszweck nicht automatisch,
muss aber durch die organisatorische Freigabe des konkreten Projekts gedeckt sein. Für
einen späteren produktiven oder kommerziellen Einsatz ist die Wörterbuchlizenz vorab
zu klären.

Dieses Projekt ist ein Forschungs- und Prüfwerkzeug und keine Kreditentscheidung,
Rechtsberatung oder regulatorische Modellfreigabe.
