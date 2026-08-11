# Offline-Transfer auf den Bankrechner

> **Layout-Hinweis:** Die bereits veröffentlichten Archive
> `data-2026-08-07` und `pd-model-v1.1.0` sind unveränderliche Snapshots und
> enthalten noch die damaligen Root-Skripte und flachen `data`-Pfade. Befehle für
> diese Archive sind unten ausdrücklich als *historisches Archivlayout* markiert.
> Ein aktueller Repository-Checkout verwendet den zentralen Einstieg
> `analyzer.py` sowie `data/raw`, `data/processed` und `data/training`.

## Empfohlener Weg für den aktuellen Code

Die neuen MD&A-Funktionen, die reale Apple-FY2024-Anfrage und die drei fiktionalen
Fälle stehen im aktuellen Repository und nicht in den unveränderlichen alten
Release-ZIPs. Auf einem für GitHub freigegebenen Rechner:

1. Den Branch
   [`agent/reorganize-project`](https://github.com/TheoFrk/10k-analyzer/tree/agent/reorganize-project)
   öffnen und **Code → Download ZIP** wählen
   oder genau diesen Branch klonen. Bis PR #4 gesondert freigegeben und gemergt ist,
   darf nicht stillschweigend `main` verwendet werden.
2. Die heruntergeladene Datei der Einfachheit halber in
   `10k-analyzer-current.zip` umbenennen.
3. Für die tatsächlich heruntergeladene ZIP lokal einen SHA-256-Wert erzeugen.
4. Repository-ZIP und selbst erzeugten Hash über einen bankseitig freigegebenen
   Kanal gemeinsam übertragen.
5. Den Hash auf dem Bankrechner vor dem Entpacken erneut berechnen und vergleichen.

macOS/Linux auf dem Quellrechner nach dem oben beschriebenen Umbenennen:

```bash
shasum -a 256 10k-analyzer-current.zip > 10k-analyzer-current.zip.sha256
```

Windows/PowerShell auf dem Quellrechner erzeugt den Sidecar:

```powershell
(Get-FileHash .\10k-analyzer-current.zip -Algorithm SHA256).Hash | Set-Content .\10k-analyzer-current.zip.sha256 -Encoding ascii
```

Auf dem Zielrechner werden beide Werte angezeigt:

```powershell
(Get-FileHash .\10k-analyzer-current.zip -Algorithm SHA256).Hash
Get-Content .\10k-analyzer-current.zip.sha256
```

Der vom Quellrechner notierte Hexwert und der neu berechnete Zielwert müssen exakt
übereinstimmen. Ein Branch-ZIP ist ein aktueller Code-Transport und kein
unveränderliches Release-Asset; deshalb wird der Hash erst nach dem Download erzeugt.
Für diese Dokumentationsfassung wird bewusst kein neues Release-ZIP gebaut und
keines der alten Archive verändert.

Danach unter PowerShell:

```powershell
Expand-Archive .\10k-analyzer-current.zip .\10k-analyzer-current
Set-Location (Get-ChildItem .\10k-analyzer-current -Directory | Select-Object -First 1).FullName
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\apple_2024_request.json --human
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\fictional_layered_request.json --human
py -3 -m unittest discover -s .\tests\mda -v
```

Diese Befehle laufen ohne EDGAR, OpenAI-Verbindung oder API-Schlüssel. Der optionale
Online-Zweitleser ist für den Bankrechner nur nach separater Netz-, Daten- und
Providerfreigabe vorgesehen. Ein Schlüssel darf nie in der Repository-ZIP liegen.
Unter Windows wird er dann ausschließlich als temporäre Sitzungsvariable gesetzt
und anschließend mit `Remove-Item Env:OPENAI_API_KEY` entfernt; eine lokale
Secret-Datei im Projekt ist nicht vorgesehen.

Große Daten sind nicht Bestandteil des Repository-ZIPs. Falls benötigt, werden die
unten beschriebenen unveränderten Release-Assets zusätzlich übertragen und nach
ihren veröffentlichten Sidecars geprüft. So muss die rund 5-GB-Zenodo-Rohdatei nicht
erneut auf den Bankrechner; für neue Konvertierungen genügt auch die bereits lokal
vorhandene Quelle und der weiter unten dokumentierte `--json-only`-Pfad.

### Eigene große Datei als geprüfte Release-Teile

Soll eine andere große Datei über GitHub bereitgestellt werden, gehört sie nicht in
die Git-Historie. Der aktuelle Code zerlegt sie streamend in standardmäßig 90 MiB
große Teile und schreibt ein SHA-256-Manifest:

```bash
python3 analyzer.py files split large-file.zip out/release-parts
python3 analyzer.py files verify out/release-parts/large-file.zip.parts.json
```

Manifest und alle `.partNNNN`-Dateien werden gemeinsam als GitHub-Release-Assets
hochgeladen. Nach dem Download auf dem Bankrechner:

```powershell
py -3 .\analyzer.py files verify .\release-parts\large-file.zip.parts.json
py -3 .\analyzer.py files join `
  .\release-parts\large-file.zip.parts.json `
  .\data\releases\large-file.zip
```

`join` schreibt atomar und veröffentlicht die Ausgabe erst nach Prüfung jedes
Einzelteils und des Gesamthashes. Vorhandene Ausgaben werden ohne bewusstes
`--force` nicht überschrieben. Der Quelldateiname muss für stabilen Transport aus
ASCII-Buchstaben, Ziffern, Punkt, Bindestrich oder Unterstrich bestehen. Die bereits
verlinkte 5-GB-Zenodo-Quelle bleibt beim Originalanbieter und muss dafür nicht erneut
geteilt werden.

## Python-Pakete und internes Nexus

Für Core und PD-Scoring ist **kein Nexus-Zugriff und kein `pip install` nötig**.
Python 3.10+ samt Standardbibliothek reicht außerdem für MD&A, SEC-/10-K-Verarbeitung
und die Core-Tests. Das ist der schlanke Bankrechner-Pfad.

Das aktuelle `pd train`, die Kalibrierung, tabellarische
Trainingsdatenaufbereitung und ihre Tests benötigen dagegen das in
`pyproject.toml` definierte Extra `.[ml]`. Es gehört in eine eigene virtuelle
Umgebung. Dafür wird auf einem freigegebenen, zum Ziel passenden Staging-Rechner ein
vollständiges Binär-Wheelhouse aus dem internen Nexus gebaut. Es muss mindestens
folgende Laufzeitkette abdecken:

- direkt: `numpy`, `pandas`, `scikit-learn`;
- transitiv: `scipy`, `joblib`, `threadpoolctl`, `python-dateutil`, `pytz`,
  `tzdata` und `six`;
- für die editierbare Projektinstallation außerdem `setuptools>=69` in einer
  konkret freigegebenen Version.

Jede Datei wird exakt gepinnt und gehasht. Das Transferarchiv enthält Wheelhouse,
bankseitig erzeugte Lockdatei und Hashmanifest; Zugangsdaten oder Nexus-URLs mit
eingebetteten Credentials dürfen nicht enthalten sein. Auf dem Bankrechner erfolgt
zuerst die Drittinstallation ausschließlich mit `--no-index`,
`--only-binary=:all:` und `--require-hashes`. Danach wird der separat gehashte
Repository-Checkout mit `--no-deps --no-build-isolation -e '.[ml]'` editierbar
eingebunden, gefolgt von `pip check` und der vollständigen Testsuite. Fehlt ein
passendes Binär-Wheel, wird nicht spontan aus einem Source-Archiv kompiliert.

Die vollständige Dependency-Matrix und alle PowerShell-Befehle stehen in
[`nexus-offline-installation.de.md`](nexus-offline-installation.de.md).
TensorFlow und PyTorch sind nicht Teil dieses Profils: Das Training verwendet
klassisches tabellarisches ML, und ihre großen plattform-/GPU-spezifischen
Binärabhängigkeiten würden Transfer und Freigabe ohne funktionalen Nutzen
vergrößern.

Die historischen PD-Archive v1.0/v1.1 bleiben davon unberührt. Ihre eingebetteten
Root-Skripte für Training und Tests sind unveränderliche
Standardbibliothek-Snapshots und benötigen kein `.[ml]`.

## Welches Paket?

`bankruptcy_pd_offline_v1.1.0.zip` ist das kleine Komplettpaket für das kalibrierte
Insolvenzmodell. Es enthält Modell, Scoring- und Trainingscode, die einzelne
komprimierte PD-Trainingsdatei mit eingebetteter CC-BY-4.0-Attribution,
Apple-/Fiktionsbeispiele und alle PD-Tests. Für reines Scoring ist nur das noch
kleinere Modellartefakt plus Code nötig; die Trainingsdatei wird erst zur
Reproduktion des Trainings gebraucht.

Alternativ können `bankruptcy_pd_training_v1.jsonl.gz` und die gleichnamige
`.sha256`-Datei einzeln übertragen werden, wenn Code und Modell schon vorhanden sind.
Das Asset enthält alle X1–X18-Rohwerte, das leakage-sichere Folgejahr-Target, den
Zeit-Split sowie Provenienz, Lizenz und feste Erwartungswerte im Manifest.

```powershell
Get-FileHash .\bankruptcy_pd_training_v1.jsonl.gz -Algorithm SHA256
Get-Content .\bankruptcy_pd_training_v1.jsonl.gz.sha256
```

`bank_transfer_default_events_2026-08-07.zip` enthält nur die neuen
Insolvenz-/Kreditereignis-Kandidaten, alle SEC-Belege, den Offline-Prüfer und die Tests.
Es ist das richtige Paket, wenn die portablen 10-K-Daten bereits auf dem Bankrechner
liegen.

`bank_transfer_full_offline_2026-08-07.zip` enthält zusätzlich die 98 portablen
10-K-Shards, AAER-Labels und das Loughran-McDonald-Wörterbuch. Die ursprünglichen
5-GB-JSON-Dateien und das 1,56-GB-SEC-Roharchiv sind bewusst nicht enthalten.

Das Paket ist für dieses akademische Forschungsprojekt bestimmt. Laut offizieller
Notre-Dame-Seite ist das Loughran-McDonald-Wörterbuch für akademische Forschung frei;
eine spätere kommerzielle Nutzung muss separat mit den Herausgebern lizenziert werden.
Der Transfer auf einen Bankrechner ist nur im freigegebenen Forschungsumfang zulässig;
für einen produktiven Einsatz ist die Lizenzfrage vorher erneut zu prüfen.

Das Insolvenzmodell ist fertig kalibriert, aber seine Zielvariable ist eng:
Chapter-7/11-Insolvenz im Folgejahr. Die breitere Zahlungsausfall-PD ist mangels
vollständiger Labels weiterhin nicht verfügbar. Die separaten SEC-Ereigniskandidaten
stehen bis zur inhaltlichen Prüfung weiterhin auf `unreviewed` und wurden nicht als
Trainingslabels verwendet.

Eine Datei pro Ziel ist sinnvoll; ein Universal-Merge ist es nicht. AAER-Enforcement,
SEC-Kandidaten und Chapter-7/11-Insolvenz haben unterschiedliche Labels und
Populationen. Das PD-Trainingsasset enthält daher weder AAER-/SEC-Daten noch das
Loughran-McDonald-Wörterbuch. Auch `status_label` fehlt absichtlich, weil es in der
Roh-CSV Zukunftsinformation über später insolvente Unternehmen enthält.

## Sicherer Transfer

1. Nur einen von der Bank freigegebenen Kanal verwenden, zum Beispiel einen
   verwalteten Datenträger, Managed File Transfer oder einen freigegebenen SFTP-Weg.
2. Keine private Cloud, private E-Mail, Tarnendung oder Umgehung von DLP- und
   Malware-Prüfungen verwenden.
3. ZIP und gleichnamige `.sha256`-Datei übertragen.
4. Den SHA-256-Wert auf dem Bankrechner vor dem Entpacken vergleichen.

PowerShell:

```powershell
Get-FileHash .\bankruptcy_pd_offline_v1.1.0.zip -Algorithm SHA256
Get-Content .\bankruptcy_pd_offline_v1.1.0.zip.sha256
```

Für eines der alten 10-K-/SEC-Pakete entsprechend:

```powershell
Get-FileHash .\bank_transfer_default_events_2026-08-07.zip -Algorithm SHA256
Get-Content .\bank_transfer_default_events_2026-08-07.zip.sha256
```

Die beiden Hexwerte müssen exakt übereinstimmen. Für das vollständige Paket den
entsprechenden Dateinamen einsetzen.

Danach entpacken:

Historisches Archivlayout von `pd-model-v1.1.0`:

```powershell
Expand-Archive .\bankruptcy_pd_offline_v1.1.0.zip .\10k_pd_model
Set-Location .\10k_pd_model\10k-analyzer-pd-v1.1.0
py -3 .\pd_score.py .\examples\pd_model\apple_2024_request.json --human
```

Für das alte SEC-Kandidatenpaket:

```powershell
Expand-Archive .\bank_transfer_default_events_2026-08-07.zip .\10k_mda_project
Set-Location .\10k_mda_project
```

## Offline-Prüfungen

### Aktuelles Repositorylayout

MD&A-Textanalyse und ihre realen/fiktionalen Erwartungswerte:

```powershell
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\apple_2024_request.json --human
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\fictional_clear_request.json --human
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\fictional_layered_request.json --human
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\fictional_explicit_distress_request.json --human
py -3 -m unittest discover -s .\tests\mda -v
```

Die Ausgabe sind deskriptive Textsignale, keine Fraud-, Insolvenz- oder
Zahlungsausfallwahrscheinlichkeit. Die formalen Filter bedeuten ausschließlich
Mindestlänge und „kein Amendment“.

PD-Modell und feste Apple-/Fiktionswerte:

```powershell
py -3 .\analyzer.py pd score .\examples\pd_model\apple_2024_simple_request.json --human
py -3 .\analyzer.py pd score .\examples\pd_model\fictional_quick_simple_request.json --human
```

Das erste vereinfachte Beispiel ergibt dieselbe Apple-PD wie das ausführliche
Audit-Schema. Der zweite Fall pinnt als schneller fiktionaler Erwartungswert
`0,87863509278874 %` und weist sechs fehlende Finanzfelder offen aus.

Für die vollständigen aktuellen PD-Tests muss das ML-Wheelhouse wie oben verlinkt
installiert sein:

```powershell
$MLPython = '.\.venv-ml\Scripts\python.exe'
& $MLPython -m unittest discover -s .\tests\pd -v
```

Trainingsdatei prüfen und Modell reproduzieren:

```powershell
py -3 .\analyzer.py pd training-file verify .\data\training\pd\bankruptcy_pd_training_v1.jsonl.gz
py -3 .\analyzer.py pd training-file summary .\data\training\pd\bankruptcy_pd_training_v1.jsonl.gz
& $MLPython .\analyzer.py pd train --training-file .\data\training\pd\bankruptcy_pd_training_v1.jsonl.gz --output .\reproduced_model.json
Get-FileHash .\reproduced_model.json -Algorithm SHA256
```

Die ursprüngliche Autoren-CSV wird nur für einen optionalen Audit oder Neuaufbau
benötigt. Im aktuellen Layout liegt sie getrennt von der abgeleiteten Trainingsdatei:

```powershell
py -3 .\analyzer.py pd download --output .\data\raw\pd\american-bankruptcy-v1\american_bankruptcy_dataset.csv
py -3 .\analyzer.py pd training-file build .\data\raw\pd\american-bankruptcy-v1\american_bankruptcy_dataset.csv .\out\bankruptcy_pd_training_v1.jsonl.gz
py -3 .\analyzer.py pd training-file verify .\out\bankruptcy_pd_training_v1.jsonl.gz
```

Der SHA-256
`c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`
gehört zum unveränderten veröffentlichten v1-Scoringartefakt. Ein aktueller
ML-Rebuild trägt zusätzlich die aufgelösten Backend-Versionen und ist absichtlich
nicht byteidentisch. Auf dem Bankrechner werden deshalb numerische Parität,
Backend-Metadaten und der zum freigegebenen Dependency-Lock gehörende Referenzhash
geprüft. Der Rebuild ersetzt das veröffentlichte Standardartefakt nicht automatisch.

SEC- und 10-K-Prüfungen im aktuellen Layout:

```powershell
py -3 -m unittest discover -s .\tests\sec -v
py -3 .\analyzer.py sec events verify --bundle .\data\processed\sec\credit_events\2026-08-07
py -3 .\analyzer.py sec events verify-documents --bundle .\data\processed\sec\credit_event_documents\2026-08-07
py -3 .\analyzer.py 10k portable verify .\data\processed\10k\portable_full\manifest.json
```

### Historisches Archivlayout

Die folgenden Befehle gelten unverändert für das entpackte v1.1-PD-Paket:

```powershell
py -3 -m unittest -v test_download_pd_data.py test_pd_dataset.py test_pd_training_file.py test_pd_features.py test_pd_math.py test_pd_train.py test_pd_score.py
```

Erwartung im entpackten PD-Paket: `Ran 154 tests`, `OK (skipped=6)`, also 148
bestandene Tests und sechs sichtbare Skips für die optionale Autoren-CSV. Das reale
Training wird aus der einzelnen Trainingsdatei ausgeführt und muss das Modell
bytegenau mit SHA-256
`c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`
reproduzieren.

Trainingsdatei im historischen Archiv prüfen und Modell reproduzieren:

```powershell
py -3 .\pd_training_file.py verify .\data\bankruptcy_pd_training_v1.jsonl.gz
py -3 .\pd_training_file.py summary .\data\bankruptcy_pd_training_v1.jsonl.gz
py -3 .\pd_train.py --training-file .\data\bankruptcy_pd_training_v1.jsonl.gz --output .\reproduced_model.json
Get-FileHash .\reproduced_model.json -Algorithm SHA256
```

Die ursprüngliche Autoren-CSV kann im historischen Archiv gepinnt geladen und ohne
Überschreiben des Release-Assets in eine separate Datei konvertiert werden:

```powershell
py -3 .\download_pd_data.py --output .\data\american_bankruptcy_dataset.csv
py -3 .\pd_training_file.py build .\data\american_bankruptcy_dataset.csv .\out\bankruptcy_pd_training_v1.jsonl.gz
py -3 .\pd_training_file.py verify .\out\bankruptcy_pd_training_v1.jsonl.gz
```

Die folgenden Befehle gelten für die historischen 10-K-/SEC-Pakete:

```powershell
py -3 -m unittest -v test_build_default_events.py
```

Erwartung beim vollständigen Paket: `OK (skipped=1)`. Übersprungen wird nur der
absichtlich optionale Volltest über 1,3 GB. Beim kleinen Default-Paket werden zusätzlich
die nicht mitgelieferten Portable- und Referenzdateitests übersprungen; erwartet wird
dort `OK (skipped=3)`.

Default-/Insolvenzdaten vollständig prüfen:

```powershell
py -3 .\build_default_events.py verify --bundle .\data\sec_credit_events_2026-08-07
py -3 .\build_default_events.py verify-documents --bundle .\data\sec_credit_event_documents_2026-08-07
```

Nur beim vollständigen Paket: alle 98 portablen MD&A-Shards entpacken und hashen:

```powershell
py -3 .\convert_data.py verify .\data\portable_full\manifest.json
```

Der optionale Unittest mit `FULL_DATA_TESTS=1` führt denselben Vollscan aus und ist
eine Alternative, kein zusätzlich notwendiger Prüfschritt.

## Erwartungswerte

- 94.967 portable 10-K-Objekte in 98 Shards: A = 84.203, B = 10.764
- 5.169 Unternehmen in der SEC-Coverage-Datei
- 1.779 Ereigniskandidaten für 810 Unternehmen
- Item 1.03: 336; Item 2.04: 1.280; historisches Item 3: 163
- 1.673 SEC-Belegdokumente: 1.553 Primärdokumente und 120 Fallbacks

CIK und SEC-Aktenzeichen in Excel immer ausdrücklich als Text importieren. Andernfalls
kann Excel führende Nullen entfernen oder Aktenzeichen als Datum umformatieren.

Die vollständige Pfad- und Befehlsmigration steht in
[`../architecture/repository-layout.de.md`](../architecture/repository-layout.de.md).
