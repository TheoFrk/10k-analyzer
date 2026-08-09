# Release Notes: `pd-model-v1.0.0`

> **Historischer Stand:** Diese Release Notes beschreiben das unveränderte
> Archivlayout von `pd-model-v1.0.0`. Dateinamen, Pfade, Größen und Hashes bleiben
> exakt auf den damaligen Release bezogen.

Erste reproduzierbare Version des separat kalibrierten Insolvenz-Forschungsmodells.

## Enthalten

- Standardbibliothek-only L2-logistische Regression mit 28 erklärbaren Merkmalen;
- Train-only-Winsorisierung und Standardisierung;
- Platt-Kalibrierung auf einem getrennten Zeitraum;
- unangetasteter prospektiver Test 2015–2018;
- echte Apple-FY2024-Anfrage mit Out-of-Domain-Warnung;
- drei fiktionale Erwartungswertfälle;
- gepinnter, atomarer Datendownloader;
- strikte Modell-/Request-Schemata und Manipulationstests;
- vollständiges Offline-Paket einschließlich CC-BY-4.0-Trainingsdatei.

## Release-Assets und Hashes

| Asset | Bytes | SHA-256 |
|---|---:|---|
| `bankruptcy_pd_offline_v1.0.0.zip` | 5.130.808 | `c4d56a0eeee2d875561ea465abbaf73533847b327c4fa112e9ba2e4216c223e1` |
| `american_listed_bankruptcy_pd12m_v1.json` | 34.071 | `c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895` |
| Trainings-CSV im ZIP | 13.196.887 | `1aff805af8d2f4368ffcd876814a4589e09905a9cbac289a7b780ed0f7a2478a` |

Zu den beiden herunterladbaren Assets wird jeweils eine gleichnamige `.sha256`-Datei
veröffentlicht.

## Testresultat

- Offline-Paket aus einem frischen Verzeichnis: 126/126 Tests bestanden.
- Gesamtes Repository: 172 Tests bestanden; ein bewusst optionaler 1,3-GB-Vollhash-
  Test des separaten 10-K-Pakets übersprungen.
- Neu erzeugtes Modell ist bytegenau identisch mit dem Release-Artefakt.

## Testmetriken 2015–2018

- 12.282 Firm-Year-Fälle, 119 Insolvenzereignisse;
- ROC-AUC 0,7583;
- Average Precision 2,525 % bei 0,969 % Basisrate;
- mittlere PD 0,817 %;
- 100,38 erwartete gegen 119 beobachtete Ereignisse;
- Brier-Score 0,009578.

Das Modell unterschätzt das Gesamtrisiko im Test leicht. Diese Einschränkung ist in
Modellkarte und jeder Ausgabe sichtbar.

## Zielgrenze

`bankruptcy_pd12m` deckt Chapter 7/11 im Folgejahr ab. Die breitere
`payment_default_pd12m` bleibt `null`, weil dafür keine vollständigen, geprüften Labels
vorliegen. Das Modell ist nicht für automatische Kreditentscheidungen freigegeben.
