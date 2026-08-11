# Welche Merkmale scannt der 10-K Analyzer – und wie funktioniert die Logik?

Diese Datei ist die kurze fachliche Referenz für zwei getrennte Analysen:

1. `pd score` schätzt eine kalibrierte Wahrscheinlichkeit für eine gerichtliche
   Chapter-7/11-Insolvenz im Folgejahr.
2. `10k analyze` beschreibt Sprache und explizite Themen in einem MD&A-Text.

Die beiden Ergebnisse werden **nicht miteinander verrechnet**. Der Text verändert
die Insolvenz-PD nicht. Weder der Textscanner noch der optionale Luna-Zweitleser
erzeugen eine Betrugs-, Insolvenz- oder allgemeine Zahlungsausfallwahrscheinlichkeit.

## 1. Insolvenz-PD: Welche Zahlen werden eingelesen?

Das Modell verwendet 17 Bilanz- und GuV-Werte. Alle Beträge müssen in **USD
Millionen** angegeben werden. Die Bezeichnungen `X1` bis `X18` stammen aus dem
American Bankruptcy Dataset. `X8` ist der Marktwert; er wird bewusst nicht
verwendet, damit das Modell keinen Börsenwert voraussetzt.

| JSON-Feld | Quelldatensatz | Bedeutung |
|---|---:|---|
| `current_assets` | X1 | Kurzfristiges Vermögen |
| `cost_of_goods_sold` | X2 | Herstellungskosten |
| `depreciation_and_amortization` | X3 | Abschreibungen und Amortisation |
| `ebitda` | X4 | EBITDA |
| `inventory` | X5 | Vorräte |
| `net_income` | X6 | Jahresüberschuss |
| `total_receivables` | X7 | Forderungen |
| `net_sales` | X9 | Nettoverkaufserlöse |
| `total_assets` | X10 | Bilanzsumme |
| `long_term_debt` | X11 | Langfristige Finanzschulden |
| `ebit` | X12 | EBIT |
| `gross_profit` | X13 | Bruttoergebnis |
| `current_liabilities` | X14 | Kurzfristige Verbindlichkeiten |
| `retained_earnings` | X15 | Gewinnrücklagen beziehungsweise kumuliertes Defizit |
| `total_revenue` | X16 | Gesamtumsatz |
| `total_liabilities` | X17 | Gesamtverbindlichkeiten |
| `operating_expenses` | X18 | Betriebsaufwendungen |

## 2. Einfache Anfrage für `pd score`

Eine Anfrage **ohne** `schema_version` wird als kompaktes Format
`simple_pd_v1` erkannt. Ein schneller fiktionaler Test kann so aussehen:

```json
{
  "company": "Fictional Quick Check GmbH",
  "case_type": "fictional",
  "as_of_date": "2019-03-01",
  "fiscal_year": 2018,
  "statement_date": "2018-12-31",
  "financials": {
    "current_assets": 180,
    "ebitda": 12,
    "net_income": -8,
    "net_sales": 420,
    "total_assets": 500,
    "long_term_debt": 160,
    "ebit": 4,
    "current_liabilities": 210,
    "retained_earnings": 40,
    "total_revenue": 420,
    "total_liabilities": 370
  }
}
```

Aufruf:

```bash
python3 analyzer.py pd score examples/pd_model/fictional_quick_simple_request.json --human
```

Pflichtfelder sind `company`, `case_type`, `as_of_date`, `fiscal_year`,
`statement_date` und ein nicht leeres Objekt `financials`. Zulässige optionale
Felder sind `request_id`, `cik`, `filing_date`, `source_url`, `source_type` und
`notes`.

Die Normalisierung ist offen nachvollziehbar:

- `currency` wird auf `USD`, `unit` auf `millions` gesetzt.
- Eine fehlende `request_id` wird deterministisch aus dem kanonischen Inhalt
  gebildet.
- Nicht angegebene der 17 Finanzfelder werden zu `null`; sie werden nicht aus
  anderen Zahlen geschätzt. Die Antwort nennt sie unter
  `request_normalization.missing_financial_fields`.
- `notes` wird ohne Angabe zu leerem Text.
- Bei `case_type: "fictional"` sind CIK, Filingdatum und reale URL unzulässig;
  `source_type` ist standardmäßig `synthetic_test_case`.
- Bei `case_type: "real"` sind CIK und SEC-Filing-URL Pflicht. Die CIK wird auf
  zehn Stellen aufgefüllt, `source_type` ist standardmäßig `SEC 10-K`, und ein
  fehlendes `filing_date` wird mit `as_of_date` belegt. Die anschließende strikte
  Prüfung verlangt eine passende HTTPS-URL unter `www.sec.gov/Archives/edgar/data/`
  und die Reihenfolge `statement_date <= filing_date <= as_of_date`.
- Unbekannte Felder, Boolesche Werte anstelle von Zahlen, `NaN`, Unendlich und
  unplausible Datumswerte werden abgelehnt.

Das vollständige, versionierte Request-Schema bleibt ebenfalls unterstützt. Eine
Anfrage mit `schema_version` wird nicht als kompaktes Format umgeschrieben.

## 3. Die 28 abgeleiteten PD-Merkmale

Aus den 17 Rohwerten entstehen exakt diese 28 Merkmale, in dieser festen
Reihenfolge:

| Nr. | Merkmal | Formel | Fachliche Bedeutung |
|---:|---|---|---|
| 1 | `log_total_assets` | `log(1 + X10)` | Logarithmierte Bilanzsumme als Größenmerkmal |
| 2 | `log_total_revenue` | `log(1 + X16)` | Logarithmierter Gesamtumsatz als zweites Größenmerkmal |
| 3 | `current_ratio` | `X1 / X14` | Kurzfristiges Vermögen je Einheit kurzfristiger Verbindlichkeiten |
| 4 | `working_capital_to_assets` | `(X1 - X14) / X10` | Kurzfristiger Finanzierungspuffer relativ zur Bilanzsumme |
| 5 | `current_assets_to_assets` | `X1 / X10` | Anteil kurzfristiger Vermögenswerte an der Bilanzsumme |
| 6 | `current_liabilities_to_assets` | `X14 / X10` | Kurzfristiger Verpflichtungsdruck relativ zur Bilanzsumme |
| 7 | `liabilities_to_assets` | `X17 / X10` | Gesamtverschuldungsquote |
| 8 | `long_term_debt_to_assets` | `X11 / X10` | Langfristige Schuldenquote |
| 9 | `retained_earnings_to_assets` | `X15 / X10` | Kumulierte Innenfinanzierung relativ zur Bilanzsumme |
| 10 | `ebit_to_assets` | `X12 / X10` | Operative Gesamtkapitalrendite |
| 11 | `ebitda_to_assets` | `X4 / X10` | EBITDA relativ zur Bilanzsumme |
| 12 | `net_income_to_assets` | `X6 / X10` | Jahresüberschuss relativ zur Bilanzsumme |
| 13 | `revenue_to_assets` | `X16 / X10` | Kapitalumschlag |
| 14 | `net_sales_to_assets` | `X9 / X10` | Nettoverkaufsumschlag |
| 15 | `gross_margin` | `X13 / X16` | Bruttoergebnis relativ zum Gesamtumsatz |
| 16 | `ebit_margin` | `X12 / X16` | EBIT-Marge |
| 17 | `ebitda_margin` | `X4 / X16` | EBITDA-Marge |
| 18 | `net_margin` | `X6 / X16` | Nettomarge |
| 19 | `cogs_to_revenue` | `X2 / X16` | Herstellungskostenquote |
| 20 | `operating_expenses_to_revenue` | `X18 / X16` | Betriebsaufwandsquote |
| 21 | `depreciation_to_revenue` | `X3 / X16` | Abschreibungsquote |
| 22 | `inventory_to_revenue` | `X5 / X16` | Vorratsbindung relativ zum Gesamtumsatz |
| 23 | `receivables_to_revenue` | `X7 / X16` | Forderungsbindung relativ zum Gesamtumsatz |
| 24 | `net_sales_to_revenue` | `X9 / X16` | Nettoverkaufserlöse relativ zum Gesamtumsatz |
| 25 | `inventory_to_cogs` | `X5 / X2` | Vorräte relativ zu den Herstellungskosten |
| 26 | `receivables_to_net_sales` | `X7 / X9` | Forderungen relativ zu den Nettoverkaufserlösen |
| 27 | `missing_input_fraction` | `missing(X1..X18 ohne X8) / 17` | Anteil fehlender Rohwerte |
| 28 | `invalid_denominator_fraction` | `nonpositive_or_missing(X2,X9,X10,X14,X16) / 5` | Anteil unbrauchbarer Nenner |

### Fehlende und ungültige Werte

- Ein fehlender Rohwert wird intern als nicht verfügbar behandelt.
- `log_total_assets` und `log_total_revenue` werden nur bei einem positiven Wert
  berechnet; andernfalls ist ihr Rohmerkmal `0`.
- Eine Ratio wird nur berechnet, wenn Zähler und Nenner vorhanden und der Nenner
  positiv ist. Andernfalls ist ihr Rohmerkmal `0`.
- `0` bedeutet hier **neutralisierter Rohwert**, nicht automatisch „wirtschaftlich
  gesund“. Die beiden Datenqualitätsmerkmale sowie Warnungen in der Antwort machen
  die Einschränkung sichtbar.
- Nicht endliche Zwischenergebnisse verlassen die Merkmalsberechnung nicht. Eine
  sehr weite numerische Sicherheitsgrenze von `-1e100` bis `1e100` verhindert
  Überläufe; sie ist keine statistische Ausreißergrenze.

## 4. So entsteht die ausgegebene Insolvenz-PD

### Schritt 1: Nur auf Training fitten

Für jedes der 28 Merkmale werden ausschließlich aus den Trainingsjahren 1999–2011
das 1-%- und 99-%-Quantil, der Mittelwert und die Standardabweichung bestimmt. Ein
neuer Wert wird zuerst auf diese Quantile begrenzt und dann standardisiert:

```text
z_j = (clip(x_j, q_0.01,j, q_0.99,j) - Mittelwert_j) / Skala_j
```

Bei einem konstanten Merkmal wird die Skala `1` verwendet. Kalibrierungs- und
Testdaten bestimmen diese Parameter nicht.

### Schritt 2: Logistische Regression

Die ungewichtete, L2-regularisierte logistische Regression berechnet:

```text
s = Intercept + Summe(Koeffizient_j * z_j), j = 1..28
p_roh = 1 / (1 + exp(-s))
```

Die feste L2-Strafe ist `0,01`; der Intercept wird nicht regularisiert. Es werden
weder Oversampling noch Klassengewichte eingesetzt. `p_roh` wird nur zur Prüfung
ausgegeben und ist nicht die veröffentlichte PD.

### Schritt 3: Platt-Kalibrierung

Auf den getrennten Jahren 2012–2014 wird eine zweite logistische Funktion an den
linearen Score angepasst:

```text
p_12m = 1 / (1 + exp(-(a * s + b)))
```

Im veröffentlichten Modellartefakt sind `a = 0.9711705524533708` und
`b = -0.05263803953678806`. Die Jahre 2015–2018 bleiben unangetasteter Test.

### Schritt 4: Relative historische Risikoklasse

Die Klasse wird erst nach der Kalibrierung anhand der 2012–2014-Population
zugeordnet:

| Klasse | Regel für `p_12m` |
|---|---:|
| sehr niedrig (relativ) | `< 0,5682712619 %` |
| niedrig (relativ) | `>= 0,5682712619 %` und `< 0,7077221723 %` |
| erhöht (relativ) | `>= 0,7077221723 %` und `< 0,8813980038 %` |
| hoch (relativ) | `>= 0,8813980038 %` und `< 1,4948919506 %` |
| sehr hoch (relativ) | `>= 1,4948919506 %` |

Die Grenzen sind historische Quantile, **keine** Ratingklassen und **keine**
Entscheidungs-, Annahme- oder Ablehnungsschwellen. Gleichheit mit einer Grenze fällt
wegen des strikt kleineren Vergleichs in das nächsthöhere Band.

### Schritt 5: Erklärung der Einzelrechnung

Für jedes Merkmal wird `standardisierter Wert * Koeffizient` berechnet. Ein
positiver Beitrag erhöht den Log-Odds-Score, ein negativer senkt ihn. Die JSON-
Antwort enthält die acht größten absoluten Beiträge; die kompakte Textausgabe zeigt
die ersten fünf. Das erklärt die Modellrechnung, aber keine Kausalität.

## 5. Welche Wahrscheinlichkeit ist verfügbar?

Verfügbar ist nur:

- `bankruptcy_pd12m`: gerichtliche Chapter-7- oder Chapter-11-Insolvenz eines
  börsennotierten US-Unternehmens im Folgejahr, als 12-Monats-Näherung.

Bewusst **nicht verfügbar** ist:

- `broader_payment_default_pd12m`: eine allgemeinere Zahlungsausfall-PD für
  verpasste Zins- oder Tilgungszahlungen, Distressed Exchanges, Covenant Defaults,
  Receivership oder bankinterne Ausfalldefinitionen.

Für diese breitere PD fehlen im Trainingsbestand vollständige Default-Labels. Das
Projekt gibt deshalb `status: "not_available"` und `probability: null` aus, statt
die Insolvenzlabels umzudeuten.

## 6. MD&A: Welche Textmerkmale werden deterministisch gescannt?

Der Textpfad bereinigt HTML-Kommentare und Tags, normalisiert Unicode und
typografische Zeichen sowie Whitespace und entfernt die Marker `##TABLE_START` und
`##TABLE_END`. Der Tabelleninhalt bleibt erhalten; die Marker werden separat
gezählt. Anschließend wird der bereinigte Text einmal tokenisiert und für alle
Gruppen wiederverwendet.

Im JSON liegen die Abschnitte unter
`mda_research_signals.group_a_scope_specificity`, `group_b_readability`,
`group_c_lm_tone`, `group_d_rhetorical_proxies`,
`supplementary_sentence_structure` und `risk_theme_mentions`.

### Gruppe A – Umfang und quantitative Spezifität

- Zahl aller Tokens (`word_count`), alphabetischer Wörter
  (`alphabetic_word_count`), Zeichen (`character_count`) und heuristischer Sätze
  (`sentence_count`);
- Tokens je Satz (`words_per_sentence`) und sichtbare Zeichen je Token
  (`visible_characters_per_word`);
- Anteil numerischer (`numeric_token_share`), Dollar- (`money_token_share`) und
  Prozenttokens (`percent_token_share`);
- Zahl der Tabellenmarker (`table_marker_count`) und Marker je 1.000 Tokens
  (`table_density_per_1000_words`).

Allgemeine Anteile verwenden alle erkannten Tokens. Sprachliche Raten der späteren
Gruppen verwenden alphabetische Wörter.

### Gruppe B – Lesbarkeit

- Fog-Vergleichsindex (`fog_index_comparison_only`):
  `0,4 * (alphabetische Wörter je Satz + 100 * Anteil komplexer Wörter)`;
- Anteil komplexer Wörter mit geschätzt mindestens drei Silben
  (`complex_word_share`);
- Anteil langer Wörter mit mehr als sechs Buchstaben
  (`long_word_share_over_6_characters`);
- Type-Token-Ratio über höchstens die ersten 1.000 alphabetischen Wörter
  (`type_token_ratio_first_1000_words`) und der tatsächlich verwendete
  Fensternenner (`type_token_window_words`).

Die Silbenheuristik zählt englische Vokalgruppen und korrigiert ein typisches
stummes End-`e`. Diese Werte sind reproduzierbare Vergleichsgrößen, keine
linguistische Ground Truth.

### Gruppe C – Loughran-McDonald-Ton

Das lokale Wörterbuch `1993-2025` liefert Anzahl und Rate je 1.000 alphabetische
Wörter für:

- negativ, positiv, Unsicherheit, Rechts-/Prozesssprache;
- einschränkende Sprache sowie schwache und starke Modalität.

Die JSON-Unterblöcke heißen `counts` und `rates`; die Kategorienamen sind
`negative`, `positive`, `uncertainty`, `litigious`, `constraining`, `weak_modal`
und `strong_modal`. Die Raten tragen jeweils den Zusatz `_per_1000_words`.

Zusätzlich gilt:

```text
Tonbalance = (positiv - negativ) / (positiv + negativ)
```

Ist der Nenner leer, wird der Wert `0` zusammen mit einem eigenen Leerindikator
ausgegeben. Die beiden Felder heißen `tone_positive_minus_negative` und
`tone_denominator_empty`. Wörterbuchtreffer sind Textkategorien und keine
Ereignislabels.

### Gruppe D – transparente rhetorische Proxys

Alle Raten beziehen sich auf 1.000 alphabetische Wörter:

| JSON-Merkmal | Im Code gezählte Ausdrücke beziehungsweise Regel |
|---|---|
| `personal_reference_per_1000_words` | `we`, `our`, `us` |
| `institutional_reference_per_1000_words` | `the company`, `management` |
| `personal_minus_institutional_per_1000_words` | persönlicher minus institutioneller Bezug |
| `hedge_per_1000_words` | `approximately`, `substantially`, `generally`, `primarily`, `certain`, `may`, `could` |
| `passive_proxy_per_1000_words` | Form von `am/is/are/was/were/be/been/being`, danach bis zu zwei Wörter und ein heuristisches Partizip |
| `future_reference_per_1000_words` | `will`, `shall`, `expect`, `expects`, `expected`, `anticipate`, `plan` |
| `past_reference_per_1000_words` | `was`, `were`, `had`, `did`, `previously`, `prior`, `historically` |
| `future_minus_past_per_1000_words` | Zukunft minus Vergangenheit |
| `causal_attribution_per_1000_words` | `due to`, `as a result of`, `attributable to` |

Die Listen sind absichtlich klein und prüfbar. Ein nicht enthaltener Ausdruck wird
nicht erraten.

### Ergänzende Satz- und Verschachtelungsmerkmale

- Anteil der Sätze mit mindestens 40 beziehungsweise mindestens 60 Tokens
  (`long_sentence_share_40_words`, `very_long_sentence_share_60_words`);
- maximale Satzlänge (`maximum_sentence_words`);
- öffnende Klammern je 1.000 Wörter (`parentheses_per_1000_words`) und maximale
  ausgeglichene Klammerungstiefe (`maximum_parenthesis_depth`);
- Semikolons je 1.000 Wörter (`semicolons_per_1000_words`);
- `although`, `despite`, `however`, `nevertheless`, `notwithstanding` und `while`
  je 1.000 Wörter (`contrast_terms_per_1000_words`).

Diese Merkmale können lange oder verschachtelte Formulierungen auffindbar machen.
Sie beweisen keine Absicht, etwas zu verbergen.

### Acht explizite Risikothemen

Die Suche arbeitet ohne Groß-/Kleinschreibung mit den folgenden festen literalen
Zeichenfolgen. `refinanc` ist bewusst ein Wortstamm. Die Trefferlogik versteht
weder Negation noch entlastenden Kontext.

| JSON-Thema | Gesuchte Zeichenfolgen |
|---|---|
| `liquidity` (Liquidität) | `liquidity`, `cash resources`, `working capital deficit`, `negative cash flow` |
| `debt_covenant` (Covenants/Kreditlinien) | `covenant`, `waiver`, `default`, `credit facility`, `borrowing base` |
| `refinancing_maturity` (Refinanzierung/Fälligkeit) | `refinanc`, `maturity`, `maturities`, `access to capital` |
| `going_concern` (Going Concern) | `going concern`, `substantial doubt`, `ability to continue` |
| `operating_pressure` (operativer Druck) | `adverse trend`, `decline`, `impairment`, `lower demand`, `material weakness`, `restructuring` |
| `concentration` (Konzentration) | `concentration`, `major customer`, `single customer`, `single supplier`, `dependent on` |
| `legal_regulatory` (Recht/Regulierung) | `enforcement`, `investigation`, `litigation`, `regulatory`, `subpoena` |
| `accounting_estimates` (Schätzungen) | `critical accounting`, `estimate`, `judgment`, `uncertain tax` |

Je Thema werden Trefferzahl und die erste Position in Prozent der Textlänge
ausgegeben. Über alle Themen wird außerdem der Anteil der Treffer im letzten
Textquartil berechnet. Die Position basiert auf Zeichen, nicht auf PDF-Seiten.

## 7. Optionale Luna-Evidenzschicht

Ohne `--send-text-to-openai` bleibt die MD&A-Analyse offline. Mit diesem expliziten
Schalter wählt die lokale, deterministische Logik höchstens 24 Passagen zu je
höchstens 1.200 Zeichen aus:

- Ein vorhandener Themenausdruck zählt vier Auswahlpunkte, höchstens drei
  Themenausdrücke gehen so ein.
- Je ein weiterer Punkt kommt für einen Themenhinweis, mindestens 40 Tokens,
  mindestens 60 Tokens, Kontrastsprache, Semikolon/öffnende Klammer und eine
  Startposition im letzten Textquartil hinzu.
- Ausgewählt werden zuerst positive Scores. Freie Plätze werden mit festen
  Positionsankern am Anfang, bei 25 %, 50 %, 75 % und am Ende ergänzt.

Bei einem Satz über 1.200 Zeichen wird ein exaktes, signalzentriertes Fenster
gebildet. An die API gehen nur Passage-ID und Passagentext; CIK, Unternehmen,
Filingdaten, URL, Dokumenthash, lokale Auswahlgründe und Positionen bleiben lokal.

Der derzeit feste Vertrag erlaubt nur `gpt-5.6-luna`. Luna darf pro Fund nur
Folgendes liefern:

- Kategorie;
- Richtung `risk`, `mitigant` oder `neutral`;
- Zeithorizont;
- Passage-ID;
- ein wörtliches Zitat aus genau dieser Passage.

Das Programm prüft jedes Zitat als exakte Teilzeichenfolge und ergänzt die
Zeichenposition lokal. Freie Wahrscheinlichkeiten, Scores, Fraud-Aussagen,
Risikoklassen oder Kreditentscheidungen sind im geschlossenen Ausgabeschema nicht
zugelassen. Jeder Fund bleibt `unreviewed`, verlangt menschliche Prüfung und ist
nicht entscheidungsfähig.

**Wichtig:** Luna verändert weder die 28 Finanzmerkmale noch den Logit, die
Kalibrierung, die Insolvenz-PD oder das relative Band. Es ist ausschließlich eine
optionale, zitatgebundene Zweitleser-Schicht für bereits lokal ausgewählte Texte.

Der austauschbare Testvertrag ist bewusst in
`tenk_analyzer/mda/openai_contract.py` gebündelt. Dort stehen Modellname, Prompt,
Grenzen und Ausgabeschema; Key-Behandlung, HTTPS-Transport und lokale
Zitatvalidierung bleiben getrennt in `openai_responses.py`.

## 8. Kurzfassung der Grenzen

- Eine Modell-PD ist eine statistische Häufigkeit, keine sichere Vorhersage.
- Die PD-Population sind historische börsennotierte US-Unternehmen von 1999–2018.
- Das Modell ist nicht für automatische Kreditentscheidungen freigegeben.
- Textmerkmale messen sichtbare Formulierungen, nicht Täuschungsabsicht.
- Ein Schlüsselworttreffer kann negiert oder entlastend gemeint sein.
- Luna sieht nur ausgewählte Passagen und nutzt laut lokalem Vertrag keine
  externen Fakten; seine Einordnung bleibt ungeprüfte Evidenz.
- Für eine echte allgemeine Zahlungsausfall-PD sind zusätzliche, vollständig
  kuratierte Default-Labels und ein eigenes kalibriertes Modell notwendig.
