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

## Schnellstart mit der vollständigen Projekt-ZIP

Für einen neuen Rechner ist dieses Release-Paket der einfachste Einstieg:

- [10k-analyzer-v1.4.0-project.zip](https://github.com/TheoFrk/10k-analyzer/releases/download/v1.4.0/10k-analyzer-v1.4.0-project.zip)
- [zugehörige SHA-256-Datei](https://github.com/TheoFrk/10k-analyzer/releases/download/v1.4.0/10k-analyzer-v1.4.0-project.zip.sha256)
- optional mit portablen 10-K-Daten:
  [10k-analyzer-v1.4.0-offline.zip](https://github.com/TheoFrk/10k-analyzer/releases/download/v1.4.0/10k-analyzer-v1.4.0-offline.zip)
  und [SHA-256](https://github.com/TheoFrk/10k-analyzer/releases/download/v1.4.0/10k-analyzer-v1.4.0-offline.zip.sha256)

Die kleine Projekt-ZIP enthält den aktuellen Code, Modellartefakte, Tests,
Dokumentation, Apple- und Fiktionsbeispiele sowie die geprüfte
7-MB-PD-Trainingsdatei. Die große Offline-ZIP enthält zusätzlich das portable
10-K-Bundle. Das 1,56-GB-SEC-Roharchiv und die rund 5 GB großen Zenodo-Rohdateien
bleiben separate Downloads, damit kein GitHub-Asset die 2-GB-Grenze überschreitet.

### Windows/PowerShell

Beide Dateien in denselben Ordner herunterladen und dort ausführen:

```powershell
$Expected = (Get-Content .\10k-analyzer-v1.4.0-project.zip.sha256).Split()[0]
$Actual = (Get-FileHash .\10k-analyzer-v1.4.0-project.zip -Algorithm SHA256).Hash.ToLowerInvariant()
if ($Actual -ne $Expected) { throw "SHA-256 stimmt nicht" }

Expand-Archive .\10k-analyzer-v1.4.0-project.zip -DestinationPath . -Force
Set-Location .\10k-analyzer-v1.4.0

py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[ml]"
python -m pip check
python .\analyzer.py pd score .\examples\pd_model\apple_2024_simple_request.json --human
```

`pip` verwendet dabei das auf dem Bankrechner konfigurierte Sonatype-Nexus-
Repository. Für `.[ml]` werden NumPy, pandas und scikit-learn samt vorhandenen
Transitiven installiert; TensorFlow und PyTorch werden von diesem Projekt nicht
benötigt.

### macOS/Linux

```bash
shasum -a 256 -c 10k-analyzer-v1.4.0-project.zip.sha256
unzip 10k-analyzer-v1.4.0-project.zip
cd 10k-analyzer-v1.4.0

python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[ml]'
python -m pip check
python analyzer.py pd score examples/pd_model/apple_2024_simple_request.json --human
```

Wenn nur vorhandene Fälle bewertet oder MD&A-Texte offline untersucht werden,
genügt sogar die Standardbibliothek ohne Installation. Die editierbare Installation
ist trotzdem empfohlen, weil damit Training und die vollständige Testsuite sofort
verfügbar sind.

### Installation prüfen

```bash
python analyzer.py --help
python analyzer.py pd score examples/pd_model/fictional_quick_simple_request.json --human
python -m unittest discover -s tests -q
```

Erwartet werden beim Apple-Beispiel `0,73 %` und beim kompakten fiktionalen Fall
`0,88 %`. Der zweite Fall weist sechs fehlende Finanzwerte offen aus. In der
vollständigen lokalen Abnahme liefen 284 Tests; davon wurde nur der optionale
Vollhash-Test des rund 1,3-GB-Archivs übersprungen. In der kleinen Projekt-ZIP
werden zusätzliche Tests für bewusst nicht enthaltene große Roh-/Korpusdateien als
`skipped` gemeldet; entscheidend ist, dass der Lauf mit `OK` statt `FAILED` endet.

### Häufigste Befehle

| Aufgabe | Befehl |
|---|---|
| Apple-PD verständlich anzeigen | `python analyzer.py pd score examples/pd_model/apple_2024_simple_request.json --human` |
| Fiktionalen Schnellfall prüfen | `python analyzer.py pd score examples/pd_model/fictional_quick_simple_request.json --human` |
| Maschinenlesbares PD-JSON erzeugen | `python analyzer.py pd score examples/pd_model/apple_2024_simple_request.json > apple_pd.json` |
| Apple-MD&A offline analysieren | `python analyzer.py 10k analyze examples/mda_analysis/apple_2024_request.json --human` |
| Fiktionalen verschachtelten Text prüfen | `python analyzer.py 10k analyze examples/mda_analysis/fictional_layered_request.json --human` |
| Trainingsdatei verifizieren | `python analyzer.py pd training-file verify data/training/pd/bankruptcy_pd_training_v1.jsonl.gz` |
| Modell reproduzieren | `python analyzer.py pd train --training-file data/training/pd/bankruptcy_pd_training_v1.jsonl.gz --output reproduced_model.json` |
| Alle Befehle anzeigen | `python analyzer.py --help` |

Für einen eigenen realen Fall wird
`examples/pd_model/apple_2024_simple_request.json` kopiert. Anschließend werden
Unternehmen, Stichtage, CIK, SEC-10-K-URL und die 17 Finanzwerte ersetzt. Für einen
rein fiktionalen Test ist
`examples/pd_model/fictional_quick_simple_request.json` die kürzeste Vorlage.
Fehlende Werte dürfen weggelassen werden, werden aber weder geschätzt noch verborgen.
Ohne `--human` entsteht immer die vollständige auditierbare JSON-Antwort.

```powershell
Copy-Item .\examples\pd_model\apple_2024_simple_request.json .\mein_unternehmen.json
python .\analyzer.py pd score .\mein_unternehmen.json --human
```

```bash
cp examples/pd_model/apple_2024_simple_request.json mein_unternehmen.json
python analyzer.py pd score mein_unternehmen.json --human
```

Vor dem zweiten Befehl wird die kopierte JSON-Datei mit einem Texteditor angepasst.
Alle Beträge stehen in USD Millionen; Datumswerte verwenden `YYYY-MM-DD`. Die genaue
Liste und Bedeutung sämtlicher Felder steht in
[`FEATURES_UND_LOGIK.md`](FEATURES_UND_LOGIK.md).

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
- Reale Apple-FY2024-Anfragen, vier fiktionale PD-Fälle und drei getrennte
  fiktionale MD&A-Textprofile mit festen Erwartungswerten.
- Ein flaches, vereinfachtes PD-Anfrageformat mit nachvollziehbaren Defaults; das
  bisherige strikte, vollständig verschachtelte Schema bleibt kompatibel.
- Reproduzierbare Einzelfiling-MD&A-Merkmale A–D mit Satzstruktur- und
  Risikothemen-Proxys; relative Merkmale E und Metadaten F sind noch nicht enthalten.
- Optionaler OpenAI-Zweitleser über einen lokalen API-Key: explizites Opt-in,
  Evidence-only-Schema, quellgetreue Zitate, lokale deutsche Erklärvorlagen und
  keine Vermischung mit der Insolvenz-PD.
- Schlanker Core und PD-Scoring laufen mit der Python-Standardbibliothek. Das
  aktuelle Training, die Kalibrierung und tabellarische Trainingsdatenaufbereitung
  verwenden das getrennte Extra `.[ml]` mit NumPy, pandas und scikit-learn.
- Umfangreiche Unit- und Integrationstests mit synthetischen Fällen,
  Manipulationsprüfungen und fest hinterlegten Erwartungswerten der realen Daten und
  Bundles.
- Ein streamendes `files split/verify/join`-Werkzeug für große Release-Assets mit
  SHA-256 je Teil und für die vollständig rekonstruierte Datei.

Die Zielgrößen und Datenpfade bleiben bewusst getrennt:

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

<a id="downloads"></a>

## Downloads

Die oben verlinkten Archive im
[`v1.4.0`-Release](https://github.com/TheoFrk/10k-analyzer/releases/tag/v1.4.0)
sind der empfohlene, unveränderliche Code-/Modell-/Trainingsstand. GitHubs Schaltfläche
**Code → Download ZIP** oder ein `git clone` liefern dagegen nur die in Git
versionierten Dateien; die bewusst nicht eingecheckte Trainingsdatei muss dann aus
dem Release `pd-model-v1.1.0` ergänzt werden. Der aktuelle Entwicklungsstand liegt
bis zur gesonderten Freigabe weiterhin auf
[`agent/reorganize-project`](https://github.com/TheoFrk/10k-analyzer/tree/agent/reorganize-project)
in Draft-PR #4 und noch nicht auf `main`.

| Aktuelles v1.4.0-Paket | Inhalt |
|---|---|
| [`10k-analyzer-v1.4.0-project.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/v1.4.0/10k-analyzer-v1.4.0-project.zip) | Code, Modell, Training, Tests, Beispiele und Dokumentation; empfohlener kleiner Einstieg |
| [`10k-analyzer-v1.4.0-offline.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/v1.4.0/10k-analyzer-v1.4.0-offline.zip) | Dasselbe Projekt plus vollständiges portables 10-K-Bundle für den Offline-Rechner |

Die folgenden großen Release-Assets bleiben unveränderte historische Snapshots. Sie
werden bei Bedarf zusätzlich zum aktuellen Repository übertragen; insbesondere
enthalten sie noch nicht den aktuellen Befehl `10k analyze` und seine neuen Beispiele.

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

Die historische Offline-/Transportfassung liegt im Release
[`pd-model-v1.1.0`](https://github.com/TheoFrk/10k-analyzer/releases/tag/pd-model-v1.1.0).
Sie ersetzt die vielen Quelldateien für das PD-Training durch ein einziges geprüftes
Asset. Innerhalb dieses unveränderten Snapshots bleibt das mathematische Modell
v1.0.0 und wird daraus byteidentisch erzeugt. Für neue Trainingsläufe des aktuellen
`.[ml]`-Backends gilt dagegen die weiter unten erklärte lock-spezifische Prüfung.

| Datei | Einsatz |
|---|---|
| [`bankruptcy_pd_training_v1.jsonl.gz`](https://github.com/TheoFrk/10k-analyzer/releases/download/pd-model-v1.1.0/bankruptcy_pd_training_v1.jsonl.gz) | Einzelne streambare PD-Trainingsdatei mit Manifest, Rohmerkmalen, Target und Splits |
| [`bankruptcy_pd_offline_v1.1.0.zip`](https://github.com/TheoFrk/10k-analyzer/releases/download/pd-model-v1.1.0/bankruptcy_pd_offline_v1.1.0.zip) | Komplettes Offline-Paket für den Bankrechner; entpackter Root `10k-analyzer-pd-v1.1.0` |
| [`american_listed_bankruptcy_pd12m_v1.json`](https://github.com/TheoFrk/10k-analyzer/releases/download/pd-model-v1.0.0/american_listed_bankruptcy_pd12m_v1.json) | Unverändertes kleines Modellartefakt aus dem Modellrelease v1.0.0 |

Zu den beiden v1.1-Assets gibt es im Release jeweils eine gleichnamige
`.sha256`-Datei. Die Prüfsumme muss vor dem Entpacken oder Verarbeiten verglichen
werden.

Die veröffentlichten Archive bleiben unveränderliche historische Snapshots und
enthalten noch das damalige flache Dateilayout. Ihre eingebetteten Anleitungen und
Befehle bleiben dafür maßgeblich. Die folgenden Entwicklungs- und
Reproduktionsbefehle beziehen sich auf das aktuelle Repositorylayout mit
`analyzer.py`, `tenk_analyzer/` und den thematisch getrennten Datenordnern.

Die ursprünglichen 5-GB-/716-MB-JSON-Dateien werden nicht nochmals auf GitHub
gespiegelt. Sie sind direkt im
[`10k-fraud-detection`-Datensatz auf Zenodo](https://doi.org/10.5281/zenodo.17121948)
verfügbar:

- [`firm_years.json`](https://zenodo.org/records/17121948/files/firm_years.json?download=1)
- [`firm_years_labels.json`](https://zenodo.org/records/17121948/files/firm_years_labels.json?download=1)

Muss eine andere große lokale Datei über GitHub transportiert werden, wird sie
nicht in die Git-Historie committed. Das neue Werkzeug erzeugt standardmäßig
90-MiB-Teile und ein prüfbares Manifest für ein **GitHub Release**:

```bash
python3 analyzer.py files split large-file.zip out/release-parts
python3 analyzer.py files verify out/release-parts/large-file.zip.parts.json
python3 analyzer.py files join \
  out/release-parts/large-file.zip.parts.json \
  out/rekonstruiert/large-file.zip
```

Alle `.partNNNN`-Dateien und das `.parts.json`-Manifest gehören gemeinsam in das
Release. `join` veröffentlicht die Zieldatei erst, wenn Teilgrößen, Einzelhashes und
Gesamthash stimmen. GitHub blockiert reguläre Git-Dateien über 100 MiB und empfiehlt
für große Binärdateien Releases; ein einzelnes Release-Asset muss unter 2 GiB
bleiben ([GitHub-Dokumentation zu großen Dateien](https://docs.github.com/en/repositories/working-with-files/managing-large-files/about-large-files-on-github),
[Release-Limits](https://docs.github.com/en/repositories/releasing-projects-on-github/about-releases)).
Asset-Dateinamen müssen aus ASCII-Buchstaben, Ziffern, Punkt, Bindestrich oder
Unterstrich bestehen, damit GitHub und Windows sie nicht umbenennen. Die
5-GB-Zenodo-Quelle bleibt wie vereinbart beim obigen Link.

Weiterführende Dokumentation:

- [Gescannte Features und genaue Entscheidungslogik](FEATURES_UND_LOGIK.md)
- [Offline-Transfer auf den Bankrechner](docs/guides/bank-transfer.de.md)
- [Nexus-/Offline-Installation optionaler Python-Pakete](docs/guides/nexus-offline-installation.de.md)
- [PD-Modell offline verwenden](docs/guides/pd-offline.de.md)
- [Modellkarte der 12M-Insolvenz-PD](docs/model-cards/bankruptcy-pd12m-v1.de.md)
- [Repository-, Daten- und Befehlsstruktur](docs/architecture/repository-layout.de.md)
- [Lokaler Datenkatalog und Zielpfade](data/README.md)
- [Versionierte Modellartefakte](models/README.md)
- [Synthetische Legacy-Wahrscheinlichkeitsdemo](docs/guides/probability-demo.de.md)
- [MD&A-Einzelfilinganalyse und optionaler LLM-Zweitleser](docs/guides/mda-analysis.de.md)
- [Release-Hinweise MD&A-Analyse v1.0.0](docs/releases/mda-analysis-v1.0.0.de.md)

## Funktionsstatus

| Bereich | Status | Bedeutung |
|---|---|---|
| 10-K-Streaming, Bereinigung und portable Konvertierung | verfügbar | offline und für große Quelldateien ausgelegt |
| Einzelfiling-MD&A-Merkmale A–D plus Struktur/Themensuche | verfügbar | deskriptive Signale, keine Wahrscheinlichkeit |
| Optionaler LLM-Zweitleser mit exakten Belegzitaten | verfügbar | nur mit `--send-text-to-openai` und `gpt-5.6-luna`; unkalibriert und prüfpflichtig |
| Relative Merkmale E, Metadaten F und vollständiges AAER-Modell | geplant | benötigt Korpus-, SQLite-, Modell- und OOT-Validierung |
| Kalibrierte Chapter-7/11-Insolvenz-PD | verfügbar | separates Finanzmodell ohne Texteingang |
| Breitere Zahlungsausfall-PD | nicht verfügbar | vollständige Default-Labels fehlen weiterhin |

## MD&A-Textanalyse sofort ausprobieren

Reales Apple-FY2024-MD&A vollständig offline:

```bash
python3 analyzer.py 10k analyze \
  examples/mda_analysis/apple_2024_request.json \
  --human
```

Ein fiktionaler Belastungsfall:

```bash
python3 analyzer.py 10k analyze \
  examples/mda_analysis/fictional_layered_request.json \
  --human
```

Der Output erklärt unter anderem Satzlänge und Klammerung, Loughran-McDonald-Ton,
Hedging sowie explizite Liquiditäts-, Covenant- und Going-Concern-Begriffe. Er heißt
bewusst **Textsignal**, nicht Betrugs- oder Ausfallwahrscheinlichkeit.

Unter Windows/PowerShell lautet der Apple-Aufruf:

```powershell
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\apple_2024_request.json --human
```

Nur nach ausdrücklicher Freigabe für öffentliche beziehungsweise synthetische Texte:

```bash
python3 analyzer.py 10k analyze \
  examples/mda_analysis/fictional_layered_request.json \
  --send-text-to-openai \
  --human
```

Der Onlinepfad unterstützt ausschließlich `gpt-5.6-luna`. Der Schlüssel kommt aus
der Prozessvariable `OPENAI_API_KEY`. Nur auf POSIX kann alternativ die private
Datei `~/.config/10k-analyzer/openai.env` außerhalb des Projekts verwendet werden;
sie benötigt Rechte `0600`, ein absoluter Alternativpfad ist über
`TENK_OPENAI_ENV_FILE` möglich. Unter Windows wird ausschließlich eine
Sitzungsvariable verwendet, nie eine Projektdatei. `.env.local` wird absichtlich
auf keiner Plattform gelesen. Extern gehen höchstens 24 ausgewählte Passagen mit je 1.200 Zeichen und
keine Dokumentmetadaten; kurze oder signalreiche Texte können dadurch trotzdem
weitgehend abgedeckt sein. Das normale lokale JSON enthält diese Passagen im
Klartext. `store: false` ist weder ein ZDR-Versprechen noch ein Ausschluss normaler
API-Datenkontrollen oder Prompt-Caching. Details zu vollständigen Offline-Replays,
Datenschutz, Schema und Interpretation stehen in
[`docs/guides/mda-analysis.de.md`](docs/guides/mda-analysis.de.md).

Der absichtlich kleine, leicht prüfbare Providervertrag liegt in
`tenk_analyzer/mda/openai_contract.py`: Modellname, Prompt, Grenzen und
Structured-Output-Schema sind dort gebündelt. Ein späterer Testwechsel erfordert
damit keine Änderung an Key-Lesen, HTTPS-Transport oder lokaler Zitatvalidierung;
die zugehörigen Snapshot-Tests müssen trotzdem mitlaufen.

## Insolvenzmodell sofort ausprobieren

Das fertige Modell benötigt weder Internet noch den 13-MB-Trainingsdatensatz:

```bash
python3 analyzer.py pd score examples/pd_model/apple_2024_simple_request.json --human
```

Alternativ funktioniert derselbe zentrale Einstieg als Modul:

```bash
python3 -m tenk_analyzer pd score examples/pd_model/apple_2024_simple_request.json --human
```

Das vereinfachte Format liegt flach vor; Währung und Einheit sind fest auf
`USD millions` gesetzt. Für reale Fälle bleiben CIK und SEC-Belegquelle Pflicht:

```json
{
  "company": "Apple Inc.",
  "case_type": "real",
  "as_of_date": "2024-11-01",
  "fiscal_year": 2024,
  "statement_date": "2024-09-28",
  "cik": 320193,
  "source_url": "https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm",
  "financials": {
    "total_assets": 364980,
    "total_revenue": 391035,
    "total_liabilities": 308030
  }
}
```

Das echte Apple-Beispiel enthält alle 17 Finanzwerte. Fehlende Werte sind im
kompakten Format zwar zulässig, werden aber nicht erfunden: intern stehen sie auf
`null`, erscheinen unter `request_normalization.missing_financial_fields` und als
Warnung in der Ausgabe. Für auditpflichtige Abläufe bleibt das ausführliche
`apple_2024_request.json` mit expliziter Provenienz verfügbar.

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

Die vier fiktionalen Fälle zeigen die vollständige Spanne der Testanfragen:

| Anfrage | erwartete 12M-Insolvenz-PD | relative Klasse |
|---|---:|---|
| `fictional_resilient_request.json` | 0,588 % | niedrig |
| `fictional_stressed_request.json` | 0,967 % | hoch |
| `fictional_severe_request.json` | 3,479 % | sehr hoch |
| `fictional_quick_simple_request.json` | 0,879 % | erhöht; 6 fehlende Werte offen ausgewiesen |

Die exakten Fließkommawerte, Klassen, Out-of-Domain-Kennzeichen und kanonischen
Response-Hashes stehen in `examples/pd_model/expected_results.json` und werden von den
Tests fest gepinnt. Die drei kompakten Eingaben haben zusätzlich ihre offen lesbaren
Erwartungswerte und vollständigen Response-Hashes in
`examples/pd_model/simple_expected_results.json`.

### Modell reproduzieren

Im aktuellen Checkout benötigen Training und Kalibrierung das ML-Extra. Auf einem
freigegebenen Entwicklungsrechner wird es editierbar installiert; für den
Bankrechner gilt stattdessen der gehashte Nexus-/Wheelhouse-Weg aus der
[Offline-Anleitung](docs/guides/nexus-offline-installation.de.md).

```bash
python3 -m venv .venv-ml
. .venv-ml/bin/activate
python3 -m pip install -e '.[ml]'
```

Die editierbare Installation bindet den vollständigen Checkout ein. Ein separat
gebautes Python-Wheel enthält nur Code und weder Modelle noch Datenassets; für einen
solchen Sonderfall muss `TENK_ANALYZER_HOME` auf den geprüften Checkout zeigen.

```bash
python3 analyzer.py pd train \
  --training-file data/training/pd/bankruptcy_pd_training_v1.jsonl.gz \
  --output reproduced_model.json
```

Ein selbst erzeugtes Forschungsartefakt ist absichtlich nicht das fest gepinnte
Release-Modell. Es muss beim Scoring daher ausdrücklich freigegeben werden:

```bash
python3 analyzer.py pd score \
  examples/pd_model/apple_2024_simple_request.json \
  --model reproduced_model.json \
  --allow-custom-model \
  --human
```

Die Trainingsdatei lässt sich unabhängig vom Training strikt prüfen und knapp
zusammenfassen:

```bash
python3 analyzer.py pd training-file verify \
  data/training/pd/bankruptcy_pd_training_v1.jsonl.gz
python3 analyzer.py pd training-file summary \
  data/training/pd/bankruptcy_pd_training_v1.jsonl.gz
```

Nur für Audit oder Neuaufbau aus der Originalquelle:

```bash
python3 analyzer.py pd download \
  --output data/raw/pd/american-bankruptcy-v1/american_bankruptcy_dataset.csv
python3 analyzer.py pd training-file build \
  data/raw/pd/american-bankruptcy-v1/american_bankruptcy_dataset.csv \
  out/bankruptcy_pd_training_v1.jsonl.gz
python3 analyzer.py pd training-file verify out/bankruptcy_pd_training_v1.jsonl.gz
```

Das Manifest ist der erste JSONL-Datensatz. Es enthält Quell-URL und -Commit,
SHA-256, CC-BY-4.0-Attribution, Zieldefinition, Zeitfenster, Splits und
Erwartungswerte. Jede Beobachtung enthält X1–X18, das aus Quellstatus und
historischer Reihenfolge leakage-sicher abgeleitete Folgejahr-Target und ihren Zeitsplit.
`status_label` wird absichtlich nicht übernommen, da es in der Autoren-CSV auf allen
Jahren später insolventer Unternehmen steht und Zukunftsinformation verraten würde.

Das veröffentlichte, vom Core-Scoring verwendete v1-Artefakt bleibt unverändert; sein
SHA-256 ist
`c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`.
Ein neuer Lauf des aktuellen ML-Backends schreibt zusätzlich NumPy-, pandas- und
scikit-learn-Versionen in das Forschungsartefakt und ist deshalb absichtlich nicht
byteidentisch mit diesem historischen Release-JSON. Der Rebuild wird gegen den
freigegebenen Dependency-Lock anhand numerischer Parität und dieser
Backend-Metadaten geprüft; er ersetzt das veröffentlichte Scoringartefakt nicht
ohne eigenen Releaseprozess.
Methodik, Kalibrierung, Testmetriken und Grenzen sind in
[`docs/model-cards/bankruptcy-pd12m-v1.de.md`](docs/model-cards/bankruptcy-pd12m-v1.de.md)
beschrieben.

Nach Installation von `.[ml]` laufen alle PD- und Download-Tests ohne weiteren
Netzzugriff. Reines Scoring benötigt das Extra weiterhin nicht:

```bash
python3 -m unittest discover -s tests/pd -v
```

Das unveränderte historische v1.1-Paket hält 154 ausgeführte Tests fest: 148
bestanden, sechs wegen der dort nicht mitgelieferten Autoren-CSV sichtbar
übersprungen. Bei der aktuellen reorganisierten Suite hängen die genaue Zahl und die
sichtbaren Skips von den lokal installierten großen Assets und dem ML-Profil ab. Im
vollständigen lokalen Datenbestand bleibt nur der bewusst separat zu aktivierende
1,3-GB-Vollhash-Test aus. Die Suite prüft unter anderem die neue Pfad-/CLI-Struktur,
deterministische Bytes, Manipulationserkennung sowie numerische Trainingsparität und
Backend-Provenienz im freigegebenen ML-Lock.

## Historisches 10-K-/SEC-Paket auf dem Bankrechner

Voraussetzung ist Python 3.10 oder neuer. Für die Offline-Prüfung ist weder Internet
noch eine SEC-API erforderlich.

Dieser Abschnitt gilt für das unveränderte Release-Asset
`bank_transfer_full_offline_2026-08-07.zip` mit seinem damaligen flachen Layout.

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
python3 analyzer.py 10k portable convert \
  --sources A B \
  --firm-years data/raw/10k/zenodo-17121948/firm_years.json \
  --firm-years-labels data/raw/10k/zenodo-17121948/firm_years_labels.json \
  --output-dir data/processed/10k/portable_full \
  --verify-after
```

Nur mit der großen Haupt-JSON arbeiten:

```bash
python3 analyzer.py 10k portable convert \
  --json-only \
  --firm-years data/raw/10k/zenodo-17121948/firm_years.json \
  --output-dir data/processed/10k/portable_json_only \
  --verify-after
```

Die Konvertierung streamt die Eingabe und lädt nicht die komplette Datei in den
Arbeitsspeicher. Ein abgebrochener Lauf kann mit `--resume` fortgesetzt werden.

## SEC-Ereignisse offline reproduzieren

Mit dem Release-Asset `sec_submissions_2026-08-07.zip` und dem portablen A-Bundle:

```bash
python3 analyzer.py sec events extract \
  --archive data/raw/sec/2026-08-07/sec_submissions_2026-08-07.zip \
  --portable-dir data/processed/10k/portable_full \
  --source-scope A \
  --output-dir data/processed/sec/credit_events/2026-08-07 \
  --snapshot-date 2026-08-07

python3 analyzer.py sec events verify \
  --bundle data/processed/sec/credit_events/2026-08-07 \
  --archive data/raw/sec/2026-08-07/sec_submissions_2026-08-07.zip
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

`data/processed/sec/credit_events/2026-08-07/sec_credit_event_candidates.csv` enthält pro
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

`tenk_analyzer.demo.probability` bleibt als reine UI-/Schemafixture erhalten. Die dort sichtbaren
Werte wie Apples erfundene `0,80 %` sind **keine Modellergebnisse** und werden weiterhin
unübersehbar als synthetisch markiert. Für echte Berechnungen ist ausschließlich
`python3 analyzer.py pd score` mit dem gehashten Modellartefakt vorgesehen. Details
der alten Fixture stehen in
[`docs/guides/probability-demo.de.md`](docs/guides/probability-demo.de.md).

## Projektstruktur

```text
analyzer.py                     einheitlicher Offline-Einstieg ohne Installation
tenk_analyzer/                  importierbares Paket; Core/Scoring schlank, Training über [ml]
tenk_analyzer/mda/              Reader, Textmerkmale, optionale LLM-Evidenz, Konvertierung
tenk_analyzer/sec/              SEC-Kandidaten extrahieren, spiegeln und prüfen
tenk_analyzer/pd/               PD-Daten, Training, Mathematik und Scoring
tenk_analyzer/demo/             ausschließlich synthetische Legacy-Schnittstellendemo
tests/{mda,sec,pd,demo}/        thematisch getrennte Unit-, Integrations- und Realdatentests
examples/pd_model/              Apple, fiktionale Fälle und Erwartungswerte
examples/mda_analysis/          reales Apple-MD&A, drei fiktionale Profile und Erwartungswerte
examples/probability_demo/      ausschließlich synthetische Legacy-Fixtures
data/raw/                       unveränderte lokale Quellen; große Dateien nicht in Git
data/catalog/                   Downloadadressen, Zielpfade, Größen und Hashes
data/reference/                 kleine autoritative AAER-/Wörterbuchdateien
data/processed/                 portable 10-K- und abgeleitete SEC-Bundles
data/training/pd/               einzelnes PD-Trainingsasset samt Prüfsumme
data/releases/                  lokale Release-Pakete bzw. deren Prüfsummen
models/pd/                      gehashtes, fertig trainiertes Modellartefakt
docs/guides/                    Bedienungs- und Transferanleitungen
docs/model-cards/               Methodik, Kalibrierung und Modellgrenzen
docs/releases/                  historische, versionsgebundene Release Notes
THIRD_PARTY_NOTICES.md          Datenquellen, Attribution und Lizenzhinweise
```

Die vollständige Pfadkonvention, Befehlsmigration und Trennung zwischen Roh-,
Referenz-, Verarbeitungs- und Trainingsdaten beschreibt
[`docs/architecture/repository-layout.de.md`](docs/architecture/repository-layout.de.md).

Bereits vorhandene Dateien aus dem früheren flachen `data/`-Ordner lassen sich
zuerst ohne Änderung planen und danach konfliktgeschützt verschieben:

```bash
python3 analyzer.py layout migrate-data
python3 analyzer.py layout migrate-data --apply
```

Der Migrationsbefehl kopiert keine großen Daten und überschreibt keine vorhandenen
Ziele. Bei einem Konflikt beendet er sich mit Exitcode `2` und lässt beide Pfade
unverändert.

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
