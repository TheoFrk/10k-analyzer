# Offline-Demo der zukünftigen PD-Anfrage

Diese kleine Standardbibliothek-only Demo zeigt, wie eine spätere Anfrage für eine
12-Monats-Insolvenz-/Zahlungsausfallwahrscheinlichkeit und eine verständliche Antwort
aussehen können.

Sie enthält **noch kein trainiertes oder kalibriertes PD-Modell**. Sichtbare
Wahrscheinlichkeiten sind feste synthetische Testwerte. Das ist im JSON und in der
Textansicht mehrfach maschinenlesbar und im Klartext gekennzeichnet.

## Schnellstart

Apple als UI-Formatbeispiel mit sichtbaren, aber erfundenen `0,80 %`:

```powershell
py -3 .\analyzer.py demo probability .\examples\probability_demo\apple_demo_request.json --human
```

Der wissenschaftlich korrekte Projekt-/Modellstatus am Beispiel desselben
Apple-Filings von 2024, ohne PD-Modell:

```powershell
py -3 .\analyzer.py demo probability .\examples\probability_demo\apple_current_status_request.json --human
```

Fiktionale Fälle:

```powershell
py -3 .\analyzer.py demo probability .\examples\probability_demo\fictional_healthy_request.json --human
py -3 .\analyzer.py demo probability .\examples\probability_demo\fictional_watchlist_request.json --human
py -3 .\analyzer.py demo probability .\examples\probability_demo\fictional_severe_request.json --human
```

Ohne `--human` wird deterministisches JSON ausgegeben, wie bei einer späteren lokalen
API oder Batch-Pipeline.

## So sieht eine Anfrage aus

```json
{
  "schema_version": 1,
  "request_id": "demo-apple-001",
  "case_id": "apple_synthetic_display",
  "cik": "0000320193",
  "as_of_date": "2024-11-01",
  "horizon_months": 12
}
```

Die CIK bleibt zehnstelliger Text, damit Excel keine führenden Nullen entfernt. Die
Demo akzeptiert bewusst nur einen 12-Monats-Horizont.

## Apple: was ist real und was ist erfunden?

Real aus dem vorhandenen portablen 10-K-Datensatz:

- Apple Inc., CIK `0000320193`
- Geschäftsjahresende `2024-09-28`
- Filing-Datum `2024-11-01`
- Form `10-K`
- [SEC-Quelldokument](https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/0000320193-24-000123.txt)

Nur für den UI-Test erfunden:

- `0,80 %` 12-Monats-PD
- Intervall `0,30 %` bis `1,60 %`
- Risikoklasse und alle erklärenden Treiber

Der zweite Fall `apple_current_status` gibt deshalb im echten `pd12m`-Block korrekt
`probability_percent: null` und `status: not_available_uncalibrated` aus. Er ist
keine Aussage über Apples heutige Kreditqualität, sondern über den aktuellen
Entwicklungsstand dieses Forschungsprojekts.

## Feste Erwartungswerte

| Testfall | sichtbare Test-PD | Intervall | Klasse | Herkunft |
|---|---:|---:|---|---|
| Apple UI-Demo | 0,80 % | 0,30–1,60 % | niedrig | reale Identität/Filing, PD erfunden |
| Projektstatus am Apple-Filing | nicht verfügbar | – | nicht verfügbar | reales Filing, kein PD-Modell |
| Nordstern Maschinenbau | 0,35 % | 0,10–0,90 % | niedrig | vollständig fiktional |
| Rivergate Components | 12,50 % | 7,00–20,00 % | hoch | vollständig fiktional |
| Helios Retail Holdings | 68,00 % | 50,00–82,00 % | sehr hoch | vollständig fiktional |

Die Werte stehen zusätzlich maschinenlesbar in
`examples/probability_demo/expected_values.json`.

## Verständliche Antwort

Die Textausgabe nennt immer:

- Unternehmen, Stichtag und Prognosehorizont;
- Wahrscheinlichkeit oder klar `nicht verfügbar`;
- Risikoklasse und Darstellungsintervall;
- erklärende Treiber;
- Herkunft der Daten;
- Warnung, ob der Wert synthetisch ist;
- Ausschluss von Kreditentscheidungen, Limits, Pricing und regulatorischer Nutzung.

Im JSON bleiben die Zielgrößen getrennt:

- `aaer_screening`: Rechnungslegungs-/Enforcement-Auffälligkeit, keine PD;
- `pd12m`: zukünftige Insolvenz-/Zahlungsausfall-Schnittstelle; in dieser Demo ist
  `probability_percent` ausnahmslos `null`;
- `synthetic_ui_example`: separat benannter Anzeigeblock; ein sichtbarer Wert stammt
  ausschließlich aus einer Fixture und trägt den Status `synthetic_display_only`;
- `eligible_for_credit_decision: false`: harter Guardrail in jedem Fall.

Die verständliche Apple-Ausgabe beginnt deshalb vor der Testzahl so:

```text
Unternehmen: Apple Inc. (CIK 0000320193)
Stand / Horizont: 2024-11-01 / 12 Monate
Status: KEIN KALIBRIERTES PD-MODELL – ECHTE PD NICHT VERFÜGBAR
Kalibrierte 12-Monats-PD: nicht verfügbar
SYNTHETISCHE UI-TEST-PD: 0,80 % – ERFUNDENER WERT
Frei gewählte UI-Testklasse: niedrig
```

## Tests

```powershell
py -3 -m unittest discover -s .\tests\demo -v
```

Erwartung: `Ran 26 tests` und `OK`.

Geprüft werden unter anderem:

- alle fünf festen Erwartungswertfälle;
- reale Apple-Metadaten gegen synthetische PD-Felder;
- Null-PD beim ehrlichen aktuellen Status;
- deterministische JSON-Bytes;
- fest gepinnte SHA-256-Werte für Katalog, Erwartungswerte und alle fünf Antworten;
- strikte zehnstellige CIK, ISO-Daten und 12-Monats-Horizont;
- Ablehnung unbekannter und doppelter JSON-Felder sowie ungültiger UTF-8-Daten;
- Ablehnung von `NaN`, Unendlich, inkonsistentem Intervall und falscher Risikoklasse;
- Validierung auch unmittelbar vor Text- und JSON-Ausgabe;
- Trennung von AAER-Screening und PD;
- kontrollierter Exitcode `2` bei ungültiger Eingabe.

## Spätere Ablösung durch ein echtes Modell

Der Fixture-Katalog ist nur ein Mock-Backend für Schnittstellen- und Verständnistests.
Er darf erst durch ein echtes Modell ersetzt werden, wenn ein fachlich geprüftes
Default-Labelset, zeitlich sauber getrennte Validierung, Kalibrierung, Modellversion,
Unsicherheitsmessung und unabhängige Freigabe vorliegen. Bis dahin sind alle sichtbaren
Prozentwerte Testdaten.

Der Python-Code liegt unter `tenk_analyzer/demo/probability.py`; `analyzer.py` ist der
stabile, installationsfreie Einstieg. Die Einordnung in die restliche
Projektstruktur beschreibt
[`../architecture/repository-layout.de.md`](../architecture/repository-layout.de.md).
