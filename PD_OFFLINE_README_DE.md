# Offline-Paket: kalibrierte 12M-Insolvenz-PD v1.0.0

Dieses Paket läuft mit Python 3.10+ und ausschließlich der Standardbibliothek. Für
Scoring und Tests ist kein Internetzugang erforderlich.

## 1. Paket vor dem Entpacken prüfen

PowerShell:

```powershell
Get-FileHash .\bankruptcy_pd_offline_v1.0.0.zip -Algorithm SHA256
Get-Content .\bankruptcy_pd_offline_v1.0.0.zip.sha256
```

Die Hexwerte müssen exakt gleich sein.

## 2. Apple-Beispiel ausführen

```powershell
Expand-Archive .\bankruptcy_pd_offline_v1.0.0.zip .\bankruptcy_pd
Set-Location .\bankruptcy_pd\10k-analyzer-pd-v1.0.0
py -3 .\pd_score.py .\examples\pd_model\apple_2024_request.json --human
```

Erwartet werden `0,73 %` und der klare Hinweis, dass FY2024 zeitlich außerhalb der
Validierung bis 2018 liegt.

## 3. Fiktionale Erwartungswertfälle

```powershell
py -3 .\pd_score.py .\examples\pd_model\fictional_resilient_request.json --human
py -3 .\pd_score.py .\examples\pd_model\fictional_stressed_request.json --human
py -3 .\pd_score.py .\examples\pd_model\fictional_severe_request.json --human
```

Erwartete PDs: 0,588 %, 0,967 % und 3,479 %. Die exakten Maschinenwerte und
Response-Hashes stehen in `examples\pd_model\expected_results.json`.

## 4. Alle Pakettests

```powershell
py -3 -m unittest -v test_download_pd_data.py test_pd_dataset.py test_pd_features.py test_pd_math.py test_pd_train.py test_pd_score.py
```

Erwartung: 126 Tests, `OK`. Der Testlauf trainiert das Modell einmal neu und vergleicht
es bytegenau mit dem mitgelieferten Artefakt.

## 5. Training reproduzieren

Die gepinnte Trainingsdatei liegt bereits unter
`data\american_bankruptcy_dataset.csv`. Ein erneuter Download ist nicht nötig.

```powershell
py -3 .\pd_dataset.py .\data\american_bankruptcy_dataset.csv
py -3 .\pd_train.py --data .\data\american_bankruptcy_dataset.csv --output .\reproduced_model.json
Get-FileHash .\reproduced_model.json -Algorithm SHA256
```

Erwarteter SHA-256:
`c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`.

## Fachliche Grenze

Die ausgegebene PD betrifft Chapter-7/11-Insolvenz im Folgejahr. Eine breitere
Zahlungsausfall-PD wird mangels vollständiger Payment-Default-Labels als nicht verfügbar
ausgegeben. Das Modell ist ein akademisches Forschungswerkzeug, keine automatische
Kreditentscheidung und kein regulatorisch freigegebenes Ratingmodell.

Methodik und Validierungswerte: `MODEL_CARD_BANKRUPTCY_PD12M_DE.md`.
Lizenz und Attribution: `THIRD_PARTY_NOTICES.md` sowie
`data\american_bankruptcy_dataset_LICENSE.md`.
