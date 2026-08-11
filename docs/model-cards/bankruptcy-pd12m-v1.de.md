# Modellkarte: kalibrierte 12M-Insolvenz-PD v1.0.0

## Kurzfassung

`american-listed-bankruptcy-pd12m-v1` ist ein vollständig offline lauffähiges,
interpretierbares Forschungsmodell für börsennotierte US-Unternehmen. Es schätzt die
Wahrscheinlichkeit einer gerichtlichen **Chapter-7- oder Chapter-11-Insolvenz im
Folgejahr** aus 17 Bilanz- und GuV-Größen.

Das Modell schätzt **nicht** die breitere bankfachliche Zahlungsausfallwahrscheinlichkeit.
Verpasste Zins- oder Tilgungszahlungen, Distressed Exchanges, Covenant Defaults und
Receiverships sind in der Zielvariable nicht vollständig enthalten. Deshalb gibt die
Schnittstelle für `broader_payment_default_pd12m` bewusst `null` aus.

Das Modell ist für akademische Frühwarnforschung und nachvollziehbare Demonstrationen
bestimmt. Es ist nicht für automatische Kreditentscheidungen oder als regulatorisch
freigegebenes Ratingmodell geeignet.

## Daten und Zielvariable

Quelle ist der anonymisierte **American Bankruptcy Dataset** von Lombardo et al. unter
CC BY 4.0. Verwendet wird der fest gepinnte letzte intakte
[Autoren-Snapshot `6317c5a`](https://github.com/sowide/bankruptcy_dataset/tree/6317c5a9a9acfb9bbd34efb111ca6fb9711c1e96)
mit SHA-256
`1aff805af8d2f4368ffcd876814a4589e09905a9cbac289a7b780ed0f7a2478a`.
Die wissenschaftliche Beschreibung steht in
[Machine Learning for Bankruptcy Prediction in the American Stock Market](https://www.mdpi.com/1999-5903/14/8/244).

Die Datei enthält 78.682 Firm-Year-Zeilen, 8.971 tatsächlich vorhandene anonymisierte
Firmenkennungen und 609 später insolvente Unternehmen. Die Autorenbeschreibung nennt
8.262 Unternehmen; dieser Widerspruch wird nicht still korrigiert. Der Loader pinnt die
tatsächliche Datei und weist abweichende Populationswerte ab.

Eine zentrale Datenbesonderheit wird vor dem Training korrigiert: `status_label=failed`
steht in der Rohdatei auf **allen** historischen Zeilen eines später insolventen
Unternehmens. Eine direkte Verwendung würde Zukunftsinformation leaken. Das Modell setzt
das 12M-Target daher nur auf der letzten vorhandenen Firm-Year-Zeile dieses Unternehmens
auf `1`; alle früheren Zeilen erhalten `0`. Das implizite Ereignisjahr ist
`fiscal_year + 1`. Damit entstehen exakt die 609 Ereignisse und die publizierte
Jahresverteilung.

Der aktuelle Upstream-Stand nach Commit `279e427` wird nicht verwendet: Dort wurden
Spalten umgeordnet und 64,54 % der Finanzwerte selektiv mit Faktor 1.000 skaliert. Die
Hash-, Header-, Populations- und Erwartungswerttests verhindern ein unbemerktes Training
auf dieser Fassung.

Für Offline-Transfer und reproduzierbares Training bündelt Release
[`pd-model-v1.1.0`](https://github.com/TheoFrk/10k-analyzer/releases/tag/pd-model-v1.1.0)
diese Daten in `bankruptcy_pd_training_v1.jsonl.gz`. Das deterministische,
streambare Format enthält als ersten Datensatz ein Manifest mit Quell-URL, Commit,
Hashes, CC-BY-4.0-Attribution, Zieldefinition und Split-Erwartungen. Danach folgen die
78.682 Beobachtungen mit anonymisierter Firmenkennung, Jahr, X1–X18, abgeleitetem
Folgejahr-Target und festem Zeitsplit. Die Rohwerte bleiben erhalten, obwohl das
aktuelle Modell X8 nicht nutzt; dadurch können transparente Feature-Änderungen später
neu geprüft werden.

`status_label` wird bewusst nicht in das Trainingsasset übernommen. Sein Informations-
gehalt ist vollständig durch das leakage-sicher abgeleitete Target und die Provenienz
dokumentiert; als Eingabefeld könnte es dagegen die spätere Insolvenz schon in frühen
Jahren verraten. Die Autoren-CSV bleibt als optionaler Audit-/Neuaufbaupfad gepinnt,
ist für normales Offline-Training aber nicht erforderlich.

Das Einzelasset gilt ausschließlich für dieses Chapter-7/11-Target. Es ist kein Merge
mit AAER-Labels, SEC-8-K-Kandidaten oder dem Loughran-McDonald-Wörterbuch und kann keine
breitere Zahlungsausfall-PD begründen.

## Zeitdesign und Kalibrierung

| Stufe | Jahre | Beobachtungen | Insolvenzen | Rate |
|---|---:|---:|---:|---:|
| Training | 1999–2011 | 55.927 | 403 | 0,721 % |
| Platt-Kalibrierung | 2012–2014 | 10.473 | 87 | 0,831 % |
| unangetasteter Test | 2015–2018 | 12.282 | 119 | 0,969 % |

Alle Winsor-Grenzen und Standardisierungsparameter werden nur auf dem Training
geschätzt. Die ungewichtete L2-logistische Regression wird ebenfalls nur dort gefittet.
Es gibt kein Oversampling und keine Klassengewichte, damit die natürliche Ereignisrate
erhalten bleibt. Eine Platt-Sigmoidfunktion wird anschließend ausschließlich auf den
Jahren 2012–2014 geschätzt. Die Jahre 2015–2018 beeinflussen weder Features,
Koeffizienten, Kalibrierung noch relative Risikoklassen.

Die Kalibrierung ist damit prospektiv geprüft, aber nicht perfekt: Im Test wurden 119
Ereignisse beobachtet, während die summierten PDs rund 100,38 erwarten. Das entspricht
einem Observed/Expected-Verhältnis von 1,185 und damit einer leichten systematischen
Unterprognose. Die mittlere PD von 0,817 % liegt knapp innerhalb des 95-%-Wilson-
Intervalls der beobachteten Rate (0,810 % bis 1,158 %). Kleine Hochrisikobins enthalten
wenige Fälle und dürfen nicht überinterpretiert werden.

## Merkmale und Erklärbarkeit

Aus den 17 erforderlichen Finanzgrößen entstehen 28 feste Merkmale:

- zwei logarithmierte Größenmerkmale;
- Liquiditäts-, Verschuldungs-, Profitabilitäts-, Margen- und Umschlagskennzahlen;
- zwei explizite Datenqualitätsmerkmale.

Marktkapitalisierung (`X8`) wird bewusst nicht verwendet. Das Modell kann dadurch auch
ohne aktuellen Börsenkurs offline ausgeführt werden. Jede Ausgabe nennt die größten
linearen Log-Odds-Beiträge. Diese Beiträge erklären die Rechnung, nicht die Ursache einer
Insolvenz.

Ausreißer werden anhand der 1-%-/99-%-Grenzen des Trainings gekappt. Die Ausgabe nennt
jedes betroffene Merkmal. Eingaben müssen wie im Trainingsdatensatz in USD Millionen
vorliegen.

## Ergebnis auf dem unangetasteten Test

| Kennzahl | Wert | Einordnung |
|---|---:|---|
| ROC-AUC | 0,7583 | Rangordnung deutlich besser als Zufall |
| Average Precision | 2,525 % | Basisrate 0,969 %; rund 2,61-fach |
| Brier-Score | 0,009578 | konstante Testbasisrate: 0,009595 |
| Brier Skill Score | 0,183 % | nur kleine Verbesserung gegen die starke Rare-Event-Nulllinie |
| LogLoss | 0,05297 | auf kalibrierten Wahrscheinlichkeiten |
| mittlere PD | 0,817 % | beobachtet 0,969 %; Unterprognose |
| Precision Top 1 % | 1,626 % | 2 Treffer in 123 Fällen |
| Precision Top 5 % | 2,927 % | 18 Treffer in 615 Fällen |

ROC-AUC und Average Precision zeigen eine brauchbare Rangordnung. Der geringe Brier
Skill Score zeigt zugleich, dass aus dem Modell kein starker individueller
Wahrscheinlichkeitsanspruch abgeleitet werden darf. Beide Aussagen gehören zusammen.

## Beispielausgaben

| Fall | 12M-Insolvenz-PD | relative historische Klasse | Hinweis |
|---|---:|---|---|
| Apple FY2024 | 0,735 % | erhöht | reale SEC-Zahlen, aber nach 2018 und damit zeitlich außerhalb der Validierung |
| Fictional Resilient | 0,588 % | niedrig | synthetischer Erwartungswerttest |
| Fictional Stressed | 0,967 % | hoch | synthetischer Erwartungswerttest |
| Fictional Severe | 3,479 % | sehr hoch | extremer synthetischer Stressfall; drei Merkmale werden gekappt |

Die relativen Klassen sind Quantile der Kalibrierungspopulation 2012–2014. Sie sind
keine Ratingklassen und keine Annahme-/Ablehnungsgrenzen.

## Wesentliche Grenzen

1. Die Unternehmen sind anonymisiert; Labels und Finanzwerte wurden nicht fallweise
   gegen Gerichtsakten oder Original-10-Ks nachgeprüft.
2. Die Quelle deckt historische börsennotierte US-Unternehmen bis 2018 ab. Andere
   Länder, private Kreditnehmer und spätere Regime sind populations- bzw. zeitfremd.
3. Das Folgejahr ist eine Firm-Year-Näherung, kein taggenauer 365-Tage-Endpunkt.
4. Die Negativklasse und Rechtszensierung werden so übernommen, wie sie die Quelle
   bereitstellt; ein unabhängiger Survivorship- und Censoring-Audit war nicht möglich.
5. Die Ausgabe schätzt Chapter 7/11. Eine breitere Payment-Default-PD benötigt separat
   kuratierte oder lizenzierte Default-Labels.
6. Apple FY2024 ist ein realer Eingabebeleg, aber kein Beweis für heutige Kalibrierung.

## Implementierung und Artefaktidentität

Das veröffentlichte v1-JSON ist ein unveränderliches, reines Datenartefakt. `pd score`
liest Koeffizienten, Vorverarbeitung und Platt-Parameter daraus und bleibt dadurch
ohne NumPy, pandas oder scikit-learn lauffähig.

Neue Trainingsläufe im aktuellen Checkout verwenden dagegen das Extra `.[ml]`.
Sie materialisieren die Zeitsplits mit pandas/NumPy, fitten und evaluieren über
scikit-learn und schreiben die konkreten Versionen unter
`training_design.implementation` in das neue Forschungsartefakt. Das macht die
Backend-Provenienz auditierbar, bedeutet aber zugleich: Ein aktueller Rebuild ist
absichtlich nicht byteidentisch mit dem historischen v1-Release. Seine Abnahme
erfolgt innerhalb eines freigegebenen Dependency-Locks über numerische Parität,
Backend-Metadaten und einen lock-spezifischen Referenzhash.

## Reproduzierbarkeit

```bash
python3 -m venv .venv-ml
. .venv-ml/bin/activate
python3 -m pip install -e '.[ml]'
python3 analyzer.py pd training-file verify \
  data/training/pd/bankruptcy_pd_training_v1.jsonl.gz
python3 analyzer.py pd training-file summary \
  data/training/pd/bankruptcy_pd_training_v1.jsonl.gz
python3 analyzer.py pd train \
  --training-file data/training/pd/bankruptcy_pd_training_v1.jsonl.gz \
  --output reproduced_model.json
python3 analyzer.py pd score examples/pd_model/apple_2024_request.json --human
```

`reproduced_model.json` ist ein neues Forschungsartefakt und darf die veröffentlichte
v1-Datei nicht ohne gesonderten Release- und Validierungsprozess überschreiben.

Optionaler Neuaufbau aus der gepinnten Autorenquelle:

```bash
python3 analyzer.py pd download \
  --output data/raw/pd/american-bankruptcy-v1/american_bankruptcy_dataset.csv
python3 analyzer.py pd training-file build \
  data/raw/pd/american-bankruptcy-v1/american_bankruptcy_dataset.csv \
  out/bankruptcy_pd_training_v1.jsonl.gz
python3 analyzer.py pd training-file verify out/bankruptcy_pd_training_v1.jsonl.gz
```

Für den historischen Release `pd-model-v1.1.0` gilt weiterhin: v1.1.0 änderte nur
Transport und damalige Standardbibliothek-Reproduktion. Modell-ID, Parameter und
Modellversion blieben v1.0.0; das veröffentlichte Modellartefakt ist byteidentisch.
Sein SHA-256 lautet:
`c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`.

Die Apple-Zahlen stammen aus dem
[Apple Form 10-K für FY2024](https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm).

Die aktuelle Modul-, Daten- und Teststruktur ist in
[`../architecture/repository-layout.de.md`](../architecture/repository-layout.de.md)
dokumentiert. Die Modellversion bleibt trotz der organisatorischen Pfadänderung
unverändert v1.0.0; ein neuer ML-Rebuild wird erst durch einen eigenen Release zum
veröffentlichten Scoringartefakt.
