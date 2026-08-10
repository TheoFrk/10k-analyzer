# Einzelne MD&A analysieren – offline und optional mit LLM

`10k analyze` untersucht den MD&A-Abschnitt eines einzelnen 10-K. Der
Standardlauf arbeitet vollständig offline und erzeugt reproduzierbare
**Textmerkmale**, keine Betrugs-, Insolvenz- oder Zahlungsausfallwahrscheinlichkeit.
Das Ergebnis fließt nicht in die separat kalibrierte 12M-Chapter-7/11-PD ein.

## Schnellstart mit vier festen Fällen

Reales Apple-FY2024-MD&A:

```bash
python3 analyzer.py 10k analyze \
  examples/mda_analysis/apple_2024_request.json \
  --human
```

Die Eingabe enthält den echten MD&A-Text aus Apples
[FY2024 Form 10-K](https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm).
Die Analyse verwendet ausschließlich den lokal gespeicherten Text; sie fragt EDGAR
nicht ab.

Drei vollständig fiktionale Vergleichsfälle:

```bash
python3 analyzer.py 10k analyze examples/mda_analysis/fictional_clear_request.json --human
python3 analyzer.py 10k analyze examples/mda_analysis/fictional_layered_request.json --human
python3 analyzer.py 10k analyze examples/mda_analysis/fictional_explicit_distress_request.json --human
```

Unter Windows/PowerShell entsprechend:

```powershell
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\apple_2024_request.json --human
py -3 .\analyzer.py 10k analyze .\examples\mda_analysis\fictional_layered_request.json --human
```

Ohne `--human` wird das vollständige, auditierbare JSON ausgegeben. Die folgenden
Werte sind fest gepinnte Regressionserwartungen, aber **keine Rangfolge von
Unternehmensrisiken und keine Schwellenwerte**:

| Fall | Tokens | negativ je 1.000 alphabetische Wörter | unsicher je 1.000 | Thementreffer | davon im letzten Textviertel | Satzspannen ab 60 Tokens |
|---|---:|---:|---:|---:|---:|---:|
| Apple FY2024, real | 2.384 | 8,26 | 10,69 | 12 | 83,33 % | 8,00 % |
| Fictional Clear | 266 | 3,76 | 3,76 | 5 | 0,00 % | 0,00 % |
| Fictional Layered | 280 | 14,44 | 43,32 | 8 | 75,00 % | 5,88 % |
| Fictional Explicit Distress | 277 | 68,59 | 21,66 | 17 | 35,29 % | 0,00 % |

Die ungerundeten Werte und Dokumenthashes stehen in
`examples/mda_analysis/expected_results.json` und werden durch Tests geprüft. Ein
Thementreffer kann auch in einer verneinten oder entlastenden Aussage stehen.
Die `--human`-Ausgabe verwendet durchgehend deutsche Labels für Kategorien,
Richtungen, Zeithorizonte und Prüfstatus.

## Geschlossener Eingabevertrag

Die JSON-Anfrage hat genau vier Root-Felder; alle sind Pflichtfelder und weitere
Felder werden abgelehnt:

```json
{
  "schema_version": 1,
  "request_id": "fictional-clear-fy2018",
  "is_fictional": true,
  "filing": {
    "cik": 9000000001,
    "name": "FICTIONAL CLEAR INDUSTRIES",
    "city": "CLEVELAND",
    "state": "OH",
    "incorp_state": "OH",
    "sic": "3569",
    "filing_type": "10-K",
    "fye": "31-12",
    "filing_date": "25-02-2019",
    "reporting_date": "31-12-2018",
    "url": "",
    "mda": "<vollständiger MD&A-Text>"
  }
}
```

Der Vertrag ist absichtlich streng:

- `schema_version` ist die Ganzzahl `1`; `1.0` und Boolesche Werte werden
  abgelehnt.
- `request_id` ist nichtleer, höchstens 200 Zeichen lang und enthält keine
  Steuerzeichen; `is_fictional` ist ein echter JSON-Boolean.
- `filing` enthält genau `cik`, `name`, `city`, `state`, `incorp_state`, `sic`,
  `filing_type`, `fye`, `filing_date`, `reporting_date`, `url` und `mda`.
- `cik` ist eine positive Ganzzahl. In der Ausgabe wird sie zehnstellig mit
  führenden Nullen dargestellt.
- Zulässige Filingtypen sind `10-K`, `10-K/A`, `10-K405`, `10-K405/A`, `10-KSB`,
  `10-KSB/A`, `10-KT`, `10-KT/A`, `10-KT405` und `10-KT405/A`.
- `filing_date` und `reporting_date` verwenden exakt `DD-MM-YYYY`; `fye` ist leer
  oder verwendet `DD-MM`. Die Ausgabe normalisiert vollständige Daten zu
  `YYYY-MM-DD`.
- `mda` ist ein String mit höchstens 240.000 Unicode-Zeichen und gleichzeitig
  höchstens 2 MiB UTF-8-Bytes.
- Die gesamte Request- oder Replay-JSON-Datei ist auf 2.359.296 Bytes
  (2 MiB + 256 KiB) und 128 Verschachtelungsebenen begrenzt; einzelne numerische
  JSON-Literale dürfen höchstens 100 Zeichen lang sein.
- UTF-8, eindeutige JSON-Schlüssel und endliche Standard-JSON-Werte sind Pflicht.

Die beiden sichtbaren **formalen Filter** prüfen ausschließlich:

1. mindestens 200 erkannte Tokens;
2. der Filingtyp endet nicht auf `/A`.

Sie sind ein Datenfilter für spätere Forschung. Bestanden oder nicht bestanden sagt
nichts über Auffälligkeit, Modellgüte, Fraud oder Ausfallrisiko aus.

## Was offline gemessen wird

- **A – Umfang und Spezifität:** Tokens, Zeichen, heuristische Satzspannen,
  Zahlen-, Geld-, Prozent- und Tabellenmarker;
- **B – Lesbarkeit:** Fog-Vergleichsmaß, geschätzte komplexe und lange Wörter sowie
  Type-Token-Ratio;
- **C – Finanzton:** negative, positive, unsichere, rechtliche, einschränkende,
  schwach und stark modale Wörter aus dem lokalen Loughran-McDonald-Wörterbuch;
- **D – rhetorische Proxys:** Selbstreferenzen, Hedging, Passivproxy,
  Zukunfts-/Vergangenheitsbezug und kausale Zuschreibungen;
- **Zusatzstruktur:** lange Satzspannen, Semikolons, Klammerdichte und maximale
  Klammerungstiefe;
- **Themensuche:** Liquidität, Covenants, Refinanzierung/Fälligkeit, Going Concern,
  operativer Druck, Konzentration, Recht/Regulierung und Schätzungen.

Noch **nicht** enthalten sind relative Merkmale **E** (Eigenhistorie und Peers),
Metadatenmerkmale **F**, ein gefittetes AAER-Modell, ein AAER-/Fraud-Score und eine
Wahrscheinlichkeitskalibrierung. Dafür wären ein korpusweiter Datenstand, zeitlich
saubere Vergleiche, Training und unabhängige Out-of-time-Validierung nötig.

## Glossar und wichtige Nenner

| Begriff | Genaue Bedeutung |
|---|---|
| `word_count` | Zahl aller erkannten Tokens, einschließlich numerischer Tokens; dies ist auch der Nenner des 200-Token-Filters. |
| alphabetische Wörter | Teilmenge der Worttokens; Nenner der LM-Raten, rhetorischen Raten und vieler Lesbarkeitswerte. |
| Satz/Satzspanne | Reproduzierbare Satzzeichenheuristik, kein linguistischer Parser und keine Ground Truth. |
| Type-Token-Ratio (TTR) | Verschiedene alphabetische Wörter geteilt durch die ersten höchstens 1.000 alphabetischen Wörter. Erst bei mindestens 1.000 Wörtern ist das Fenster längenvereinheitlicht; darunter wird der gesamte Text verwendet. `type_token_window_words` zeigt den tatsächlich verwendeten Nenner. |
| Fog-Index | Vergleichsmaß aus Tokens je Satzspanne und heuristisch geschätzten komplexen Wörtern; keine Qualitäts- oder Risikoklasse. |
| `table_marker_count` | Zahl der gefundenen Start- **und** Endmarker, nicht die Zahl vollständiger Tabellen. Unausgeglichene Marker werden separat ausgewiesen. |
| Zeichenposition | Offset im deterministisch bereinigten Text. „Spät“ bedeutet Zeichenposition im letzten Viertel, nicht Seite oder Tokenposition. |
| Thementreffer | Richtungslose Suchheuristik; Negationen, Mitiganten und zitierte Aussagen können mitzählen. |

Die normale JSON-Ausgabe enthält unter `candidate_passages` die lokal ausgewählten
Passagen samt Klartext, Gründen und Zeichenpositionen. Wer das JSON speichert, muss
es daher wie den zugrunde liegenden Text behandeln.

## Optionaler OpenAI-Zweitleser

Nur `--send-text-to-openai` löst einen externen Request aus:

```bash
python3 analyzer.py 10k analyze \
  examples/mda_analysis/fictional_layered_request.json \
  --send-text-to-openai \
  --human
```

Ohne den Schalter werden weder Schlüssel gelesen noch Providerdaten übertragen.
Der Onlinevertrag unterstützt ausschließlich `gpt-5.6-luna`; auch
`--llm-model` akzeptiert nur genau diese Kennung.

### Welche Daten den Rechner verlassen

Der Request enthält ausschließlich eine feste Aufgabenbeschreibung und höchstens
24 lokal ausgewählte Passagen mit jeweils höchstens 1.200 Zeichen. Pro Passage gehen
nur die lokale ID und der Text in den Provider-Payload; Auswahlgründe,
Zeichenpositionen, Name, CIK, Filingdaten, URL und Dokumenthashes werden nicht
übertragen. Bei kurzen oder
signalreichen Texten können die ausgewählten Passagen trotzdem einen großen Teil
oder nahezu den gesamten Inhalt abdecken.

Der Prompt fordert höchstens acht priorisierte Antwortthemen; der lokale Validator
verwirft in jedem Fall mehr als zwölf. Weitere feste Grenzen sind 2.500 Output-Tokens
und 1.000.000 Response-Bytes. Der Request verwendet ein geschlossenes Structured-
Outputs-Schema, `store: false`, deaktivierte Trunkierung, keine Tools und keinen
Gesprächsverlauf. `store: false` ist **keine** Zusage von Zero Data Retention;
normale API-Datenkontrollen oder Prompt-Caching können weiterhin gelten.
Providerregeln und Bankrichtlinien müssen separat geprüft werden; maßgeblich sind
die jeweils aktuellen
[OpenAI-API-Datenkontrollen](https://developers.openai.com/api/docs/guides/your-data).

### Schlüssel sicher bereitstellen

Bevorzugt wird eine kurzlebige Prozessvariable:

```bash
export OPENAI_API_KEY="<Schlüssel aus freigegebenem Secret-Store>"
python3 analyzer.py 10k analyze request.json --send-text-to-openai --human
unset OPENAI_API_KEY
```

Alternativ liest das Programm **nur auf POSIX-Systemen** standardmäßig die externe
Datei `~/.config/10k-analyzer/openai.env`. Auf macOS wäre das beispielsweise
`/Users/<benutzername>/.config/10k-analyzer/openai.env`:

```bash
mkdir -p ~/.config/10k-analyzer
umask 077
printf 'OPENAI_API_KEY=<Schlüssel aus freigegebenem Secret-Store>\n' \
  > ~/.config/10k-analyzer/openai.env
chmod 600 ~/.config/10k-analyzer/openai.env
```

Ein abweichender Ort ist nur über einen absoluten Pfad zulässig:

```bash
export TENK_OPENAI_ENV_FILE="/absoluter/nicht-synchronisierter/pfad/openai.env"
```

Unter Windows muss der Schlüssel ausschließlich als Variable der aktuellen Sitzung
gesetzt und danach entfernt werden:

```powershell
$env:OPENAI_API_KEY = "<Schlüssel aus freigegebenem Secret-Store>"
py -3 .\analyzer.py 10k analyze .\request.json --send-text-to-openai --human
Remove-Item Env:OPENAI_API_KEY
```

Das Projekt liest absichtlich weder `.env.local` noch `.env` aus dem Repository.
Eine Secret-Datei gehört insbesondere nicht in einen synchronisierten
Projektordner. Secret-Dateien im Projekt oder in üblichen macOS-Cloud-Wurzeln werden
abgelehnt. Die Datei muss regulär, UTF-8-codiert und höchstens 16.384 Bytes groß
sein; symbolische Links sind unzulässig. Auf POSIX muss sie dem aktuellen Benutzer
gehören und exakt Rechte `0600` haben. Der Schlüssel selbst ist auf 4.096 druckbare
ASCII-Zeichen ohne Leerraum begrenzt.

Unter Windows gibt es absichtlich keinen lokalen Secret-Datei-Fallback. Der
Schlüssel wird nicht persistent im Repository oder in einer Projektdatei abgelegt.

### Geschlossene Evidenzantwort und lokale Erklärungen

Luna darf ausschließlich ein Objekt mit `topics` zurückgeben. Jedes Thema enthält
genau Kategorie, Richtung (`risk`, `mitigant`, `neutral`), Zeithorizont,
Passage-ID und Originalzitat. Modellgenerierte Zusammenfassungen, Erklärungen,
Limitierungen, PDs, Wahrscheinlichkeiten, Fraud-/Betrugsaussagen, Risikoklassen,
Kreditentscheidungen oder freie Insolvenz-/Defaultbehauptungen sind im geschlossenen
Provider-Schema nicht zulässig.

Dieser Vertrag ist als Prompt `mda_evidence_prompt_v2` und LLM-Schema-Version `2`
gepinnt. Die äußere MD&A-Analyseausgabe behält davon getrennt ihre eigene
Schema-Version.

Der Prompt fordert höchstens acht Einträge; lokal werden mehr als zwölf abgelehnt.
`passage_id` ist ein nichtleerer Text von höchstens 20 Zeichen. `evidence_quote`
muss lokal exakt auffindbar sein, mindestens zwei Wortbestandteile und acht
alphanumerische Zeichen enthalten und darf höchstens 500 Zeichen lang sein.
Zusätzliche Root- oder Themenfelder werden abgelehnt.

```json
{
  "topics": [
    {
      "category": "debt_covenant",
      "direction": "risk",
      "time_horizon": "near_term",
      "passage_id": "P008",
      "evidence_quote": "temporary waiver"
    }
  ]
}
```

Jedes Originalzitat wird lokal wortgetreu gegen die ausgewählte Passage geprüft.
Erst danach erzeugt der Python-Code die deutsche Zusammenfassung, die Erklärung je
Kategorie/Richtung, die Limitierungen sowie `human_review_required=true` und
`eligible_for_credit_decision=false` aus festen lokalen Vorlagen. Ein im Filing
selbst vorhandener Begriff wie „default“ kann deshalb als gebundenes Originalzitat
erscheinen, ist aber keine freie Behauptung des Modells. Das engere Schema reduziert
Fehlverwendung; es beweist keine vollständige oder richtige Evidenzauswahl. Jede
Ausgabe bleibt menschlich zu prüfen.

## Vollständige Live-Ausgabe offline replayen

Eine live erzeugte **Gesamtausgabe** kann gespeichert werden:

```bash
mkdir -p out
python3 analyzer.py 10k analyze \
  examples/mda_analysis/fictional_layered_request.json \
  --send-text-to-openai \
  > out/fictional_layered_live.json
```

Auf einem Offline-Rechner wird genau diese Datei direkt eingelesen:

```bash
python3 analyzer.py 10k analyze \
  examples/mda_analysis/fictional_layered_request.json \
  --llm-response out/fictional_layered_live.json \
  --human
```

Das Replay führt keinen Provideraufruf aus. Es vergleicht den bereinigten
Dokumenthash, validiert das geschlossene Antwortschema und bindet jedes Zitat erneut
an die lokal rekonstruierten Passagen. Alternativ ist die exakt geschlossene rohe
Evidence-only-Antwort wie `fictional_layered_llm_response.json` zulässig. Eine
alleinstehende bereits angereicherte oder hybride Antwort wird abgelehnt; angereicherte
Felder werden nur als Teil der vollständigen Analyzer-Gesamtausgabe akzeptiert.

## Tests

```bash
python3 -m unittest discover -s tests/mda -v
```

Die Tests pinnen Apple und alle drei fiktionalen Fälle, Schema- und Größenfehler,
Merkmalsnenner, Satz-/Passagenpositionen, den garantierten Offline-Standard,
Provider-Mocks, Secret-Dateirechte, Luna-Bindung, das Evidence-only-Schema, lokal
erzeugte Erklärungen, vollständige Replay-Ausgaben und die wortgetreue Zitatbindung.
