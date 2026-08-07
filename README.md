# 10-K MD&A Early-Warning Screening

Offline nutzbare Werkzeuge und geprüfte Datenpakete für ein textbasiertes
Frühwarn-Screening von 10-K-MD&A-Abschnitten. Das Repository enthält außerdem einen
separaten, nachvollziehbaren Datenpfad für Insolvenz- und Kreditereignisse aus
SEC-8-K-Meldungen.

> **Wichtiger Status:** Es gibt jetzt ein separat kalibriertes Forschungsmodell für
> die Wahrscheinlichkeit einer gerichtlichen Chapter-7/11-Insolvenz im Folgejahr.
> Es wurde auf einem lizenzierten historischen Finanzdatensatz trainiert und nicht auf
> den ungeprüften SEC-8-K-Kandidaten. Eine breitere Zahlungsausfall-PD bleibt bewusst
> `nicht verfügbar`, weil `Item 2.04` auch Covenant-, Beschleunigungs- oder strittige
> Trigger enthalten kann. Kein Bestandteil ist für automatische Kreditentscheidungen
> freigegeben.

## Was ist enthalten?

- Verlustfreie Konvertierung der rund 5,6 GB großen Zenodo-JSON-Quellen in 98
  portable, deterministische `jsonl.gz`-Shards.
- Option `--json-only`, falls nur `firm_years.json` verarbeitet werden soll.
- Offline-Extraktion relevanter SEC-8-K-Ereigniskandidaten aus einem festen
  SEC-Bulk-Snapshot, ohne EDGAR-Zugriff auf dem Bankrechner.
- Gespiegelte SEC-Belegdokumente für 1.673 Kandidatenmeldungen.
- Kalibriertes, interpretierbares 12M-Insolvenzmodell mit zeitlich getrenntem
  Training (1999–2011), Platt-Kalibrierung (2012–2014) und unangetastetem Test
  (2015–2018).
- Eine einzelne, deterministische und komprimierte PD-Trainingsdatei mit Rohwerten,
  leakage-sicherem Ziel, Zeitsplit, Provenienz und Lizenzangaben für den Offline-
  Rechner.
- Reale Apple-FY2024-Anfrage sowie drei fiktionale Erwartungswertfälle.
- Standardbibliothek-only Python-Code; keine Installation externer Pakete nötig.
- Mehr als 150 Unit- und Integrationstests mit synthetischen Fällen,
  Manipulationsprüfungen und fest hinterlegten Erwartungswerten der realen Daten und
  Bundles.

Die beiden Zielgrößen bleiben bewusst getrennt:

1. **AAER-/Fraud-Screening:** Die Zenodo-AAER-Daten dienen als Labels für bekannte
   Bilanzierungs-/Enforcement-Auffälligkeiten.
2. **Insolvenz-PD:** Ein separates Finanzmodell schätzt Chapter-7/11-Insolvenz im
   Folgejahr. Seine Labels stammen aus dem American Bankruptcy Dataset, nicht aus
   AAER oder ungeprüften SEC-Kandidaten.
3. **Breitere Zahlungsausfall-PD:** Dafür reichen weder AAER noch ungeprüfte
   8-K-Item-2.04-Kandidaten. Sie bleibt bis zu einer separat kuratierten oder
   lizenzierten Default-Datenbasis nicht verfügbar.

Eine gemeinsame Universal-Trainingsdatei für diese Ziele wäre fachlich falsch:
AAER-Enforcement, SEC-Ereigniskandidaten und Chapter-7/11-Insolvenz sind verschiedene
Zielgrößen mit unterschiedlichen Populationen und Labeldefinitionen. Die einzelne
Trainingsdatei bündelt deshalb nur alle für **das Insolvenz-PD-Target** benötigten
Beobachtungen und Metadaten. Andere Projektquellen werden nicht hineingemischt.

## Downloads

Alle großen Dateien liegen im GitHub-Release
[`data-2026-08-07`](https://github.com/TheoFrk/10k-analyzer/releases/tag/data-2026-08-07),
damit das Git-Repository klein und schnell klonbar bleibt.

| Datei | Größe | Einsatz |
|---|---:|---|
| [`bank_transfer_full_offline_2026-08-07.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/data-2026-08-07/bank_transfer_full_offline_2026-08-07.zip) | ca. 1,35 GB | Für dieses akademische Forschungsprojekt auf dem Bankrechner: Code, Tests, AAER-Daten, Loughran-McDonald-Wörterbuch, 98 portable 10-K-Shards und SEC-Ereignis-/Dokumentbundles |
| [`bank_transfer_default_events_2026-08-07.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/data-2026-08-07/bank_transfer_default_events_2026-08-07.zip) | ca. 14,8 MB | Nur SEC-Kreditereigniskandidaten, Belege, Prüfer und Tests |
| [`sec_submissions_2026-08-07.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/data-2026-08-07/sec_submissions_2026-08-07.zip) | 1.556.242.184 Bytes | Vollständiger, unveränderter SEC-Submissions-Snapshot zur Reproduktion |

Die frühere rein synthetische Wahrscheinlichkeits-Schnittstellendemo bleibt für
Schema-/UI-Tests im Git-Repository erhalten. Das neue reale Modell liegt in einem
separaten Release; dadurch bleibt der geprüfte 1,35-GB-Datensnapshot unverändert.

Die aktuelle Offline-/Transportfassung liegt im Release
[`pd-model-v1.1.0`](https://github.com/TheoFrk/10k-analyzer/releases/tag/pd-model-v1.1.0).
Sie ersetzt die vielen Quelldateien für das PD-Training durch ein einziges geprüftes
Asset. Das mathematische Modell bleibt v1.0.0 und wird daraus byteidentisch erzeugt.

| Datei | Einsatz |
|---|---|
| [`bankruptcy_pd_training_v1.jsonl.gz`](https://github.com/TheoFrk/10k-analyzer/releases/download/pd-model-v1.1.0/bankruptcy_pd_training_v1.jsonl.gz) | Einzelne streambare PD-Trainingsdatei mit Manifest, Rohmerkmalen, Target und Splits |
| [`bankruptcy_pd_offline_v1.1.0.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/pd-model-v1.1.0/bankruptcy_pd_offline_v1.1.0.zip) | Komplettes Offline-Paket für den Bankrechner; entpackter Root `10k-analyzer-pd-v1.1.0` |
| [`american_listed_bankruptcy_pd12m_v1.json`](https://github.com/TheoFrk/10k-analyzer/releases/download/pd-model-v1.0.0/american_listed_bankruptcy_pd12m_v1.json) | Unverändertes kleines Modellartefakt aus dem Modellrelease v1.0.0 |

Zu den beiden v1.1-Assets gibt es im Release jeweils eine gleichnamige
`.sha256`-Datei. Die Prüfsumme muss vor dem Entpacken oder Verarbeiten verglichen
werden.

Die ursprünglichen 5-GB-/716-MB-JSON-Dateien werden nicht nochmals auf GitHub
gespiegelt. Sie sind direkt im
[`10k-fraud-detection`-Datensatz auf Zenodo](https://doi.org/10.5281/zenodo.17121948)
verfügbar:

- [`firm_years.json`](https://zenodo.org/records/17121948/files/firm_years.json?download=1)
- [`firm_years_labels.json`](https://zenodo.org/records/17121948/files/firm_years_labels.json?download=1)

## Insolvenzmodell sofort ausprobieren

Das fertige Modell benötigt weder Internet noch den 13-MB-Trainingsdatensatz:

```bash
python3 pd_score.py examples/pd_model/apple_2024_request.json --human
```

Erwarteter Kernausschnitt:

```text
Unternehmen: Apple Inc.
12M-Insolvenz-PD: 0,73 %
Relative historische Risikoklasse: erhöht (relativ)
Breitere Zahlungsausfall-PD: nicht verfügbar (dafür fehlen vollständige Labels).
...
Zeitlich außerhalb der Validierung: ja
```

Die Apple-Zahlen stammen aus dem echten
[FY2024 Form 10-K](https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm).
Der Score ist trotzdem nur eine transparente Demonstration: 2024 liegt außerhalb des
validierten Zeitraums bis 2018.

Die drei fiktionalen Fälle zeigen die vollständige Spanne der Testanfragen:

| Anfrage | erwartete 12M-Insolvenz-PD | relative Klasse |
|---|---:|---|
| `fictional_resilient_request.json` | 0,588 % | niedrig |
| `fictional_stressed_request.json` | 0,967 % | hoch |
| `fictional_severe_request.json` | 3,479 % | sehr hoch |

Die exakten Fließkommawerte, Klassen, Out-of-Domain-Kennzeichen und kanonischen
Response-Hashes stehen in `examples/pd_model/expected_results.json` und werden von den
Tests fest gepinnt.

### Modell reproduzieren

```bash
python3 pd_train.py \
  --training-file data/bankruptcy_pd_training_v1.jsonl.gz \
  --output models/american_listed_bankruptcy_pd12m_v1.json
```

Die Trainingsdatei lässt sich unabhängig vom Training strikt prüfen und knapp
zusammenfassen:

```bash
python3 pd_training_file.py verify data/bankruptcy_pd_training_v1.jsonl.gz
python3 pd_training_file.py summary data/bankruptcy_pd_training_v1.jsonl.gz
```

Nur für Audit oder Neuaufbau aus der Originalquelle:

```bash
python3 download_pd_data.py --output data/american_bankruptcy_dataset.csv
python3 pd_training_file.py build \
  data/american_bankruptcy_dataset.csv \
  out/bankruptcy_pd_training_v1.jsonl.gz
python3 pd_training_file.py verify out/bankruptcy_pd_training_v1.jsonl.gz
```

Das Manifest ist der erste JSONL-Datensatz. Es enthält Quell-URL und -Commit,
SHA-256, CC-BY-4.0-Attribution, Zieldefinition, Zeitfenster, Splits und
Erwartungswerte. Jede Beobachtung enthält X1–X18, das aus Quellstatus und
historischer Reihenfolge leakage-sicher abgeleitete Folgejahr-Target und ihren Zeitsplit.
`status_label` wird absichtlich nicht übernommen, da es in der Autoren-CSV auf allen
Jahren später insolventer Unternehmen steht und Zukunftsinformation verraten würde.

Der erwartete Modellhash ist
`c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`.
Methodik, Kalibrierung, Testmetriken und Grenzen sind in
[`MODEL_CARD_BANKRUPTCY_PD12M_DE.md`](MODEL_CARD_BANKRUPTCY_PD12M_DE.md) beschrieben.

Alle PD- und Download-Tests laufen offline:

```bash
python3 -m unittest -v \
  test_download_pd_data.py \
  test_pd_dataset.py \
  test_pd_training_file.py \
  test_pd_features.py \
  test_pd_math.py \
  test_pd_train.py \
  test_pd_score.py
```

Im entpackten PD-Paket werden 154 Tests ausgeführt: 148 bestehen, sechs werden wegen
der absichtlich nicht mitgelieferten optionalen Autoren-CSV sichtbar übersprungen.
Der Lauf prüft unter anderem deterministische Bytes, Manipulationserkennung und die
bytegenaue Modellreproduktion aus dem Einzelasset. Im vollständigen lokalen Projekt
laufen 201 Tests; 200 bestehen und nur der bewusst optionale 1,3-GB-Vollhash-Test wird
übersprungen.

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

## Synthetische Legacy-Schnittstellendemo

`probability_demo.py` bleibt als reine UI-/Schemafixture erhalten. Die dort sichtbaren
Werte wie Apples erfundene `0,80 %` sind **keine Modellergebnisse** und werden weiterhin
unübersehbar als synthetisch markiert. Für echte Berechnungen ist ausschließlich
`pd_score.py` mit dem gehashten Modellartefakt vorgesehen. Details der alten Fixture
stehen in [`PROBABILITY_DEMO_README_DE.md`](PROBABILITY_DEMO_README_DE.md).

## Projektstruktur

```text
config.py                       zentrale, geprüfte Konfiguration
data_reader.py                  Streaming-Reader und Textnormalisierung
convert_data.py                 JSON -> portable gzip-JSONL-Shards
build_default_events.py         SEC-Kandidaten extrahieren und prüfen
test_build_default_events.py    Unit-, Integrations- und Realdatentests
download_pd_data.py             gepinnte intakte Finanzdaten sicher herunterladen
pd_dataset.py                   leakage-sichere Folgejahr-Labels und Zeit-Splits
pd_training_file.py             einzelnes PD-Trainingsasset bauen, prüfen und lesen
pd_features.py                  28 interpretierbare Finanzkennzahlen
pd_math.py                      Regression, Platt-Kalibrierung und Metriken
pd_train.py                     reproduzierbarer Train-/Kalibrier-/Testlauf
pd_score.py                     strikte Offline-JSON- und Klarsichtausgabe
data/bankruptcy_pd_training_v1.jsonl.gz  einzelnes PD-Trainingsasset im Release/Offline-ZIP
models/                         gehashtes, fertig trainiertes Modellartefakt
examples/pd_model/              Apple, fiktionale Fälle und Erwartungswerte
test_pd_training_file.py        Format-, Manipulations- und Reproduzierbarkeitstests
test_pd_*.py                    weitere Daten-, Mathematik-, Trainings- und Scoringtests
probability_demo.py             offline PD-Schnittstellendemo mit Testfixtures
test_probability_demo.py        26 Erwartungswert- und Guardrail-Tests
examples/probability_demo/      ausschließlich synthetische Legacy-Fixtures
data/sec_credit_events_*/       kompakte Kandidaten- und Coverage-Daten
data/sec_credit_event_documents_*/  Offline-Belege und Index
BANK_TRANSFER_README_DE.md       kurze Anleitung für den Datentransfer
MODEL_CARD_BANKRUPTCY_PD12M_DE.md  Methodik, Kalibrierung und Modellgrenzen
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

Der American Bankruptcy Dataset steht im gepinnten Autoren-Repository unter CC BY
4.0. Attribution, Quellcommit, Hash und die von diesem Projekt vorgenommenen
Transformationen sind in [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)
dokumentiert und zusätzlich in das Manifest der Einzeldatei eingebettet. Die
abgeleitete Trainingsdatei darf damit für dieses Forschungsprojekt unter Beibehaltung
der Attribution weitergegeben werden.

Der Speicherort auf einem Bankrechner ändert den Forschungszweck nicht automatisch,
muss aber durch die organisatorische Freigabe des konkreten Projekts gedeckt sein. Für
einen späteren produktiven oder kommerziellen Einsatz ist die Wörterbuchlizenz vorab
zu klären.

Dieses Projekt ist ein Forschungs- und Prüfwerkzeug und keine Kreditentscheidung,
Rechtsberatung oder regulatorische Modellfreigabe.
