# Nexus- und Offline-Installation des ML-Extras

## Zwei klar getrennte Installationsprofile

Der aktuelle Repository-Checkout hat ein schlankes Core-Profil und das optionale
Extra `ml`:

| Profil | Benötigt für | Installation |
|---|---|---|
| Core / Scoring | `pd score`, `pd training-file build/verify/summary`, vorhandene Modellartefakte, MD&A-Analyse, SEC-/10-K-Prüfungen und Core-Tests | Python 3.10+; für `analyzer.py` keine Paketinstallation nötig |
| ML / Training | aktuelles `pd train`, Kalibrierung, tabellarische Split-Materialisierung während des Trainings und die zugehörigen Tests | editierbare Projektinstallation mit `.[ml]` |

Auf einem freigegebenen Rechner mit Nexus-Zugriff lautet die normale
Entwicklungsinstallation vom Repository-Root:

```powershell
py -3.10 -m venv .venv-ml
$Python = '.\.venv-ml\Scripts\python.exe'
& $Python -m pip install --index-url https://nexus.bank.example/repository/pypi-group/simple -e '.[ml]'
& $Python -m pip check
```

Der direkte Befehl `python -m pip install -e '.[ml]'` ist praktisch für die
Entwicklung, löst die zulässigen Versionsbereiche aber jeweils neu auf. Für einen
reproduzierbaren Banktransfer wird deshalb der weiter unten beschriebene Hash-Lock
mit einem Wheelhouse verwendet.

Die Installation bleibt absichtlich **editierbar an den vollständigen Checkout
gebunden**. Das erzeugbare Python-Wheel enthält nur den Programmcode, nicht die
separat verteilten Modelle, Wörterbücher oder großen Datenassets. Wer den
Console-Befehl aus einem reinen Code-Wheel startet, muss `TENK_ANALYZER_HOME` auf
einen geprüften vollständigen Checkout setzen; für den dokumentierten Bankpfad ist
stattdessen direkt `-e '.[ml]'` vorgesehen.

Scoring bleibt absichtlich unabhängig vom ML-Stack:

```powershell
py -3 .\analyzer.py pd score .\examples\pd_model\apple_2024_request.json --human
```

Die bereits veröffentlichten Archive `pd-model-v1.0.0` und `pd-model-v1.1.0` sind
unveränderliche historische Standardbibliothek-Snapshots. Deren eingebettete
`pd_train.py`- und Testbefehle brauchen NumPy, pandas und scikit-learn nicht. Das
`.[ml]`-Extra gilt für den **aktuellen Checkout**, nicht rückwirkend für diese
Archive.

## Direkte Dependency-Matrix aus `pyproject.toml`

Die Projektgrenzen sind bewusst weiter als ein reproduzierbarer Lock. Eine
Bankfreigabe muss innerhalb dieser Grenzen je Zielplattform exakt auflösen.

| Direktes Paket | Projektgrenze | Zweck im aktuellen ML-Pfad | Wichtige Laufzeitabhängigkeiten |
|---|---|---|---|
| [`numpy`](https://pypi.org/project/numpy/) | `>=2.1.3,<3` | numerische Arrays und lineare Algebra | keine weiteren Python-Laufzeitpakete; natives Plattform-Wheel |
| [`pandas`](https://pypi.org/project/pandas/) | `>=2.2.3,<3` | tabellarische Eingabe, Aufbereitung und Prüfungen | NumPy, `python-dateutil`, `pytz`, `tzdata` |
| [`scikit-learn`](https://pypi.org/project/scikit-learn/) | `>=1.6.1,<1.9` | Modelltraining und Kalibrierung | NumPy, SciPy, `joblib`, `threadpoolctl` |

Die Untergrenzen sind mit Python 3.10 vereinbar. Höhere, noch zulässige Releases
können ihre Python-Mindestversion anheben; beispielsweise verlangt scikit-learn
1.8 Python 3.11, während 1.7.2 noch Python 3.10 unterstützt. Deshalb braucht jede
Python-Minor-Version einen eigenen Lock und ein eigenes Wheelhouse. Ein Lock für
CPython 3.12 darf nicht für CPython 3.10 wiederverwendet werden.

Die Referenz-Metadaten der Projektuntergrenzen nennen:

- pandas 2.2.3: `python-dateutil>=2.8.2`, `pytz>=2020.1`,
  `tzdata>=2022.7` und eine Python-abhängige NumPy-Untergrenze; die direkte
  Projektgrenze `numpy>=2.1.3` ist strenger;
- scikit-learn 1.6.1: `numpy>=1.19.5`, `scipy>=1.6.0`, `joblib>=1.2.0` und
  `threadpoolctl>=3.1.0`; auch hier ist die direkte NumPy-Projektgrenze strenger;
- `python-dateutil`: transitiv zusätzlich `six`.

Maßgeblich ist trotzdem die `METADATA`-Datei jedes **tatsächlich ausgewählten
Wheels**, nicht die Untergrenze oder eine bewegliche „latest“-Version.

## Präzise Nexus-Prüfliste

Für das Extra `.[ml]` sind folgende Namen in der aufgelösten Lieferkette zu prüfen:

1. **Direkte ML-Abhängigkeiten:** `numpy`, `pandas`, `scikit-learn`.
2. **Pflichttransitive Laufzeitpakete:** `scipy`, `joblib`, `threadpoolctl`,
   `python-dateutil`, `pytz`, `tzdata` und `six`.
3. **Projekt-Buildanforderung:** `setuptools>=69`, weil die editierbare
   Installation das in `pyproject.toml` festgelegte Setuptools-Backend verwendet.
4. **Installationswerkzeug:** eine bankseitig freigegebene `pip`-Version. `wheel`
   ist nur aufzunehmen, wenn der interne Bereitstellungsprozess es ausdrücklich
   benötigt; es ist keine Analyzer-Laufzeitabhängigkeit.

`narwhals` ist nicht Teil der Basisabhängigkeiten der vom Projekt zugelassenen
scikit-learn-Stände bis 1.8. Es wird nur aufgenommen, wenn die Metadaten des konkret
gesperrten Wheels es verlangen. pandas-Extras wie `openpyxl`,
`xlsxwriter`, `pyarrow` oder `matplotlib` sind ebenfalls nicht Bestandteil von
`.[ml]` und dürfen nicht pauschal mitgespiegelt werden.

Die Projekttests verwenden `unittest`; `pytest`, `pytest-cov` und die jeweiligen
Upstream-Testextras sind deshalb keine Pflichtpakete. Native Bibliotheken, die in
NumPy-/SciPy-Wheels bereits gebündelt sind, etwa eine BLAS/LAPACK-Implementierung,
sind keine zusätzlichen PyPI-/Nexus-Pakete, müssen aber in Lizenz-, Malware- und
SBOM-Prüfungen des ausgewählten Wheels berücksichtigt werden.

Für den empfohlenen Wheel-only-Prozess sind keine Compilerpakete nötig. Wird ein
Quellbuild separat genehmigt, muss das Nexus-Team die Build-Abhängigkeiten aus
`pyproject.toml` jedes gepinnten Source-Archives vollständig ableiten; bei diesem
Stack können dazu `Cython`, `meson-python`, `meson`, `ninja` und eine
Compiler-/BLAS-/LAPACK-Toolchain gehören. Fehlt im Standardprozess ein passendes
Wheel, wird abgebrochen statt spontan lokal kompiliert.

## Warum TensorFlow und PyTorch fehlen

Das aktuelle Training ist ein klassischer, tabellarischer NumPy-/pandas-/
scikit-learn-Pfad. Scoring verwendet das gespeicherte Modellartefakt und bleibt in
der Standardbibliothek. Der Code benötigt weder neuronale Netze noch GPU-Runtimes;
TensorFlow oder PyTorch würden daher keine aktuelle Funktion freischalten.

Beide Frameworks bringen große, plattform- und häufig GPU-spezifische
Binärlieferketten mit. CPU-/CUDA-/ROCm-Varianten, native Bibliotheken und
Treiberkopplungen würden Wheelhouse, Angriffs- und Lizenzprüffläche sowie den
Offline-Reproduktionsaufwand erheblich vergrößern. Falls später ein neuronaler
Benchmark fachlich begründet wird, bekommt er eine eigene experimentelle Umgebung,
einen separaten Hash-Lock und eine gesonderte Modell- und IT-Freigabe.

## Reproduzierbaren Lock vorbereiten

Das Repository enthält absichtlich keine plattformunabhängige
`requirements-nexus-ml.lock`: Eine solche Datei wäre für unterschiedliche
Python-Versionen und Betriebssysteme irreführend. Der bankseitige Paketprozess muss
aus `pyproject.toml` innerhalb der angegebenen Bereiche eine vollständige Datei
erzeugen, in der:

- jedes direkte, transitive und für die Offline-Installation benötigte Buildpaket
  exakt mit `==` gepinnt ist;
- jeder zulässige Wheel-Kandidat einen SHA-256-Hash trägt;
- Ziel-Python, Betriebssystem, CPU-Architektur und Erstellungsdatum dokumentiert
  sind; und
- `setuptools>=69` in einer konkret freigegebenen Version enthalten ist.

Die folgenden Befehle verwenden `requirements-nexus-ml.lock` als Namen für dieses
**bankseitig erzeugte Artefakt**. Die Datei wird nicht vom Repository geliefert.

## Wheelhouse auf dem Staging-Rechner erzeugen

Der Staging-Rechner muss dem Bankziel entsprechen: gleiches Betriebssystem, gleiche
CPU-Architektur und gleiche Python-Minor-Version. Für ein Windows-x64-Ziel mit
CPython 3.10 wird also ebenfalls Windows x64 mit CPython 3.10 verwendet.

```powershell
$StagingRoot = (Get-Location).Path
$NexusSimple = 'https://nexus.bank.example/repository/pypi-group/simple'
$Lock = Join-Path $StagingRoot 'requirements-nexus-ml.lock'
$Wheelhouse = Join-Path $StagingRoot 'wheelhouse'

New-Item -ItemType Directory -Force $Wheelhouse | Out-Null
py -3.10 -m pip download `
  --index-url $NexusSimple `
  --only-binary=:all: `
  --require-hashes `
  --dest $Wheelhouse `
  --requirement $Lock
```

Zugangsdaten gehören in die von der Bank freigegebene Credential-/`pip`-
Konfiguration und nie in URL, Lockdatei, Shell-Historie oder Transferarchiv. In der
wirksamen `pip`-Konfiguration darf kein zusätzlicher Paketindex eingetragen sein.
Für eine interne CA ist die freigegebene Zertifikatskonfiguration beziehungsweise
`--cert C:\Pfad\bank-ca.pem` zu verwenden. `--trusted-host` ist kein Ersatz, weil
es die TLS-Prüfung abschwächt.

Vor dem Transfer wird das Wheelhouse in einer leeren Umgebung geprüft. Dabei werden
zuerst die gehashten Dritt- und Buildpakete installiert und anschließend der lokal
vorliegende, separat gehashte Repository-Checkout editierbar eingebunden:

```powershell
py -3.10 -m venv .venv-wheelcheck
$Python = (Resolve-Path '.\.venv-wheelcheck\Scripts\python.exe').Path
& $Python -m pip install `
  --no-index `
  --find-links $Wheelhouse `
  --only-binary=:all: `
  --require-hashes `
  --requirement $Lock

Set-Location C:\FreigegebenerPfad\10k-analyzer
& $Python -m pip install `
  --no-index `
  --find-links $Wheelhouse `
  --no-deps `
  --no-build-isolation `
  -e '.[ml]'
& $Python -m pip check
& $Python -m unittest discover -s .\tests -v
```

`--no-index` verhindert einen Fallback auf das Internet. `--require-hashes` schützt
die heruntergeladenen Pakete; die lokale editierbare Projektinstallation wird
separat durch den SHA-256-Wert der Repository-ZIP beziehungsweise des freigegebenen
Checkouts gebunden. `--no-deps --no-build-isolation` verhindert bei diesem zweiten
Schritt eine erneute Auflösung oder einen verdeckten Paketdownload.

## Transfer und Installation auf dem Bankrechner

Lock und Wheelhouse werden zusammen verpackt und gehasht:

```powershell
$Manifest = Join-Path $StagingRoot 'wheelhouse-sha256.csv'
$Archive = Join-Path $StagingRoot 'nexus-ml-wheelhouse-win-cp310.zip'

Get-ChildItem $Wheelhouse -File | Sort-Object Name | ForEach-Object {
  [pscustomobject]@{
    File = $_.Name
    SHA256 = (Get-FileHash $_.FullName -Algorithm SHA256).Hash
  }
} | Export-Csv $Manifest -NoTypeInformation -Encoding UTF8

Compress-Archive `
  -Path $Wheelhouse, $Lock, $Manifest `
  -DestinationPath $Archive
Get-FileHash $Archive -Algorithm SHA256
```

Repository-ZIP, ML-Wheelhouse-ZIP und ihre getrennt notierten SHA-256-Werte werden
nur über einen freigegebenen Transferkanal weitergegeben. Auf dem Bankrechner zuerst
beide Archivhashes vergleichen und beide Archive entpacken. Danach:

```powershell
$ProjectRoot = 'C:\FreigegebenerPfad\10k-analyzer'
$TransferRoot = 'C:\FreigegebenerPfad\nexus-ml-wheelhouse-win-cp310'
$Wheelhouse = Join-Path $TransferRoot 'wheelhouse'
$Lock = Join-Path $TransferRoot 'requirements-nexus-ml.lock'

py -3.10 -m venv (Join-Path $ProjectRoot '.venv-ml')
$Python = Join-Path $ProjectRoot '.venv-ml\Scripts\python.exe'
& $Python -m pip install `
  --no-index `
  --find-links $Wheelhouse `
  --only-binary=:all: `
  --require-hashes `
  --requirement $Lock

Set-Location $ProjectRoot
& $Python -m pip install `
  --no-index `
  --find-links $Wheelhouse `
  --no-deps `
  --no-build-isolation `
  -e '.[ml]'
& $Python -m pip check
```

Abschließende Funktions- und Versionsprüfung:

```powershell
& $Python -c "from importlib.metadata import version; names=['numpy','pandas','scikit-learn','scipy','joblib','threadpoolctl','python-dateutil','pytz','tzdata','six','setuptools']; print('\n'.join(f'{n}=={version(n)}' for n in names))"
& $Python .\analyzer.py pd score .\examples\pd_model\apple_2024_request.json --human
& $Python .\analyzer.py pd train --help
& $Python -m unittest discover -s .\tests -v
& $Python -m pip freeze --all
```

Für die Auditspur werden Python-/pip-Version, `pip check`, `pip freeze --all`,
Lockdatei, Repository- und Wheelhouse-Hashes sowie das Testergebnis gemeinsam
protokolliert.

## Abnahmekriterien

Das ML-Profil gilt erst als offline reproduzierbar, wenn:

- Ziel-Python, Betriebssystem und Architektur dokumentiert sind;
- jede direkte, transitive und benötigte Buildabhängigkeit exakt gepinnt und
  gehasht ist;
- ausschließlich freigegebene Binär-Wheels aus Nexus enthalten sind;
- die Drittinstallation mit `--no-index`, `--only-binary=:all:` und
  `--require-hashes` erfolgreich war;
- die editierbare Projektinstallation offline mit
  `--no-deps --no-build-isolation -e '.[ml]'` erfolgreich war;
- `pip check`, Training-/Kalibrierungsprüfungen und die vollständige Testsuite
  erfolgreich sind; und
- Repository-, Archiv- und Einzeldateihashes vor und nach dem Transfer
  übereinstimmen.
