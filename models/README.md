# Modellartefakte

Dieser Ordner enthaelt kleine, versionierte und direkt offline nutzbare
Modellartefakte. Trainingsquellen und grosse Trainingsdateien liegen getrennt unter
`data/` beziehungsweise in GitHub Releases.

## Kalibrierte 12M-Insolvenz-PD

- Modell: `pd/american_listed_bankruptcy_pd12m_v1.json`
- SHA-256:
  `c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`
- Dateigroesse: 34.071 Bytes
- Ziel: gerichtliche Chapter-7/11-Insolvenz im Folgejahr
- Modellversion: 1.0.0

Die gleichnamige `.sha256`-Datei im Ordner `pd/` ist die maschinenlesbare
Pruefsumme. Das Modell
wird aus `data/training/pd/bankruptcy_pd_training_v1.jsonl.gz` byteidentisch
reproduziert, sofern dieses Release-Asset lokal installiert wurde.

Eine breitere Zahlungsausfallwahrscheinlichkeit ist nicht Bestandteil dieses
Artefakts. AAER-Auffaelligkeit, SEC-Ereigniskandidaten und Insolvenz-PD bleiben
getrennte Zielgroessen. Das Modell ist ein akademisches Forschungswerkzeug und
nicht fuer automatische Kreditentscheidungen oder eine regulatorische
Modellfreigabe bestimmt.
