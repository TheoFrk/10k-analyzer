# Offline-Paket: kalibrierte 12M-Insolvenz-PD v1.1.0

Das veröffentlichte v1.1.0-Paket läuft mit Python 3.10+ und ausschließlich der
Standardbibliothek. Im aktuellen Repository-Checkout bleibt `pd score`
Standardbibliothek-only; aktuelles Training, Kalibrierung, tabellarische
Trainingsdatenaufbereitung und die zugehörigen Tests benötigen dagegen das Extra
`.[ml]`. Nach dessen Offline-Installation ist kein Internetzugang erforderlich.

> **Layout-Hinweis:** Das veröffentlichte v1.1.0-ZIP bleibt ein unveränderlicher
> Snapshot mit Root-Skripten und `data\bankruptcy_pd_training_v1.jsonl.gz`.
> Der aktuelle Repository-Checkout verwendet dagegen `analyzer.py`, das Paket
> `tenk_analyzer` und `data\training\pd`. Beide Aufrufvarianten sind unten
> getrennt ausgewiesen.

## 1. Paket vor dem Entpacken prüfen

PowerShell:

```powershell
Get-FileHash .\bankruptcy_pd_offline_v1.1.0.zip -Algorithm SHA256
Get-Content .\bankruptcy_pd_offline_v1.1.0.zip.sha256
```

Die Hexwerte müssen exakt gleich sein.

## 2. Apple-Beispiel ausführen

```powershell
Expand-Archive .\bankruptcy_pd_offline_v1.1.0.zip .\bankruptcy_pd
Set-Location .\bankruptcy_pd\10k-analyzer-pd-v1.1.0
py -3 .\pd_score.py .\examples\pd_model\apple_2024_request.json --human
```

Im aktuellen Repository-Checkout lautet derselbe Aufruf:

```powershell
py -3 .\analyzer.py pd score .\examples\pd_model\apple_2024_request.json --human
```

Erwartet werden `0,73 %` und der klare Hinweis, dass FY2024 zeitlich außerhalb der
Validierung bis 2018 liegt.

## 3. Fiktionale Erwartungswertfälle

Vom Root des aktuellen Repository-Checkouts:

```powershell
py -3 .\analyzer.py pd score .\examples\pd_model\fictional_resilient_request.json --human
py -3 .\analyzer.py pd score .\examples\pd_model\fictional_stressed_request.json --human
py -3 .\analyzer.py pd score .\examples\pd_model\fictional_severe_request.json --human
```

Erwartete PDs: 0,588 %, 0,967 % und 3,479 %. Die exakten Maschinenwerte und
Response-Hashes stehen in `examples\pd_model\expected_results.json`.

Im historischen v1.1-ZIP wird für dieselben JSON-Dateien weiterhin das dort
enthaltene Root-Skript `pd_score.py` verwendet.

## 4. Alle Pakettests

Im aktuellen Checkout zuerst `.[ml]` über den geprüften Nexus-/Wheelhouse-Weg
installieren. Details:
[`nexus-offline-installation.de.md`](nexus-offline-installation.de.md).

```powershell
$MLPython = '.\.venv-ml\Scripts\python.exe'
& $MLPython -m unittest discover -s .\tests\pd -v
```

Im aktuellen Repositorylayout prüft dieser Lauf das Trainingsasset auf
Manipulationen, trainiert das Modell neu und prüft numerische Parität sowie die
protokollierten Backend-Versionen. Im historischen v1.1-ZIP gilt weiterhin dessen
eingebetteter Befehl mit den sieben Root-Testdateien; dort lautet der festgehaltene Stand
`Ran 154 tests`, `OK (skipped=6)`.

## 5. Training reproduzieren

Im aktuellen Checkout liegt die einzelne, gepinnte Trainingsdatei unter
`data\training\pd\bankruptcy_pd_training_v1.jsonl.gz`. Ein Download weiterer Quellen
ist nicht nötig. Das aktuelle Training wird in der bereits vorbereiteten
`.[ml]`-Umgebung ausgeführt:

```powershell
py -3 .\analyzer.py pd training-file verify .\data\training\pd\bankruptcy_pd_training_v1.jsonl.gz
py -3 .\analyzer.py pd training-file summary .\data\training\pd\bankruptcy_pd_training_v1.jsonl.gz
& $MLPython .\analyzer.py pd train --training-file .\data\training\pd\bankruptcy_pd_training_v1.jsonl.gz --output .\reproduced_model.json
Get-FileHash .\reproduced_model.json -Algorithm SHA256
```

Im unveränderten v1.1-ZIP bleiben stattdessen `pd_training_file.py`, `pd_train.py`
und der flache `data`-Pfad gültig. Diese historischen Skripte laufen weiterhin ohne
das aktuelle ML-Extra.

Der SHA-256
`c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`
gilt nur für das unveränderte veröffentlichte v1-Artefakt und den historischen
v1.1-Standardbibliothek-Snapshot. Ein aktueller ML-Rebuild schreibt zusätzlich
NumPy-, pandas- und scikit-learn-Versionen in das Artefakt und ist absichtlich nicht
byteidentisch. Er wird gegen den freigegebenen Dependency-Lock anhand numerischer
Parität, Backend-Metadaten und eines lock-spezifischen Referenzhashs geprüft.

Das `jsonl.gz` enthält ein selbstbeschreibendes Manifest und 78.682 Firm-Year-
Beobachtungen. Gespeichert werden die rohen X1–X18, der feste Zeitsplit und das
leakage-sicher abgeleitete Folgejahr-Target. Quell-Commit, Quellhash,
CC-BY-4.0-Attribution und alle festen Erwartungswerte stehen direkt im Manifest.
`status_label` ist nicht enthalten: Dieses Feld markiert in der Rohquelle auch frühe
Jahre später insolventer Firmen und würde dem Modell Zukunftsinformation geben.

## 6. Optionaler Audit-/Neuaufbaupfad

Nur wenn die abgeleitete Datei gegen die Autorenquelle geprüft oder neu gebaut werden
soll, wird die 13-MB-CSV benötigt:

```powershell
py -3 .\analyzer.py pd download --output .\data\raw\pd\american-bankruptcy-v1\american_bankruptcy_dataset.csv
py -3 .\analyzer.py pd training-file build .\data\raw\pd\american-bankruptcy-v1\american_bankruptcy_dataset.csv .\out\bankruptcy_pd_training_v1.jsonl.gz
py -3 .\analyzer.py pd training-file verify .\out\bankruptcy_pd_training_v1.jsonl.gz
```

Für das normale Offline-Training ist dieser Pfad unnötig. Die Einzeldatei gehört nur
zum Insolvenz-PD-Target; AAER-Labels, SEC-Ereigniskandidaten und das
Loughran-McDonald-Wörterbuch werden bewusst nicht mit ihr vermischt.

## Fachliche Grenze

Die ausgegebene PD betrifft Chapter-7/11-Insolvenz im Folgejahr. Eine breitere
Zahlungsausfall-PD wird mangels vollständiger Payment-Default-Labels als nicht verfügbar
ausgegeben. Das Modell ist ein akademisches Forschungswerkzeug, keine automatische
Kreditentscheidung und kein regulatorisch freigegebenes Ratingmodell.

Methodik und Validierungswerte:
[`../model-cards/bankruptcy-pd12m-v1.de.md`](../model-cards/bankruptcy-pd12m-v1.de.md).
Lizenz und Attribution: [`../../THIRD_PARTY_NOTICES.md`](../../THIRD_PARTY_NOTICES.md)
sowie das eingebettete Manifest der Trainingsdatei. Pfadkonvention und Migration:
[`../architecture/repository-layout.de.md`](../architecture/repository-layout.de.md).
