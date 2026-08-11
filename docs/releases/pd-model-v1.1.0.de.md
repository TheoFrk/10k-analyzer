# Release Notes: `pd-model-v1.1.0`

> **Historischer Stand:** Diese Release Notes beschreiben das unveränderte
> Archivlayout von `pd-model-v1.1.0`. Die darin genannten Root-Skripte, Assetnamen,
> Größen und Hashes werden nicht nachträglich an das aktuelle Paketlayout angepasst.

Offline-/Transport-Update für das kalibrierte Insolvenz-Forschungsmodell. Die
Modellmethodik und das Modellartefakt bleiben v1.0.0; das Training aus dem neuen
Einzelasset reproduziert den bestehenden Modell-SHA-256 bytegenau.

## Was sich ändert

- `bankruptcy_pd_training_v1.jsonl.gz` ersetzt für den Offline-Rechner die
  ursprüngliche CSV und weitere Begleitdateien;
- der erste JSONL-Datensatz ist ein selbstbeschreibendes Manifest mit Quelle, Commit,
  Hashes, CC-BY-4.0-Attribution, Zieldefinition, Transformationen und Split-
  Erwartungswerten;
- 78.682 Beobachtungen enthalten anonymisierte Firmenkennung, Jahr, rohe X1–X18,
  leakage-sicheres Folgejahr-Target und festen Zeitsplit;
- `status_label` ist ausgeschlossen, weil es auf allen historischen Zeilen später
  insolventer Unternehmen steht und als Eingabe Zukunftsinformation leaken würde;
- `pd_training_file.py build`, `verify` und `summary` bauen und prüfen das Asset;
- `pd_train.py --training-file ...` trainiert direkt daraus ohne Ursprungs-CSV;
- das Offline-ZIP nutzt den Root-Ordner `10k-analyzer-pd-v1.1.0`.

Die Bündelung gilt nur für das Chapter-7/11-Insolvenz-Target. AAER-Labels,
SEC-8-K-Kandidaten und das Loughran-McDonald-Wörterbuch bleiben getrennte Datenpfade;
ein Universal-Merge würde unterschiedliche Zieldefinitionen vermischen. Die gepinnte
Autoren-CSV bleibt als optionaler Audit-/Neuaufbaupfad dokumentiert.

## Release-Assets und Hashes

| Asset | Bytes | SHA-256 |
|---|---:|---|
| `bankruptcy_pd_training_v1.jsonl.gz` | 7.044.363 | `9226a9749ae7d1349eaacfd79b090bad84b4286a5e459036aabc1ef002fc8d51` |
| `bankruptcy_pd_training_v1.jsonl.gz.sha256` | 101 | `b502bfdf1d32c0efd22899abcc057ce3de70fb3f8447b95884d2d3d3a6742d4d` |
| `bankruptcy_pd_offline_v1.1.0.zip` | 7.160.235 | `198a336a49278977671e832bd12299328229cca5082a6d7de1109a11ad5282ac` |
| `bankruptcy_pd_offline_v1.1.0.zip.sha256` | 99 | `7483d62fe9be3bee40562ae91fd8a0cc577e500dfb354933fbc86bade58d8ab9` |

Release: <https://github.com/TheoFrk/10k-analyzer/releases/tag/pd-model-v1.1.0>

## Unverändertes Modell

- Modell-ID: `american-listed-bankruptcy-pd12m-v1`
- Modellversion: `1.0.0`
- Modell-SHA-256:
  `c2dbe6bd6face44bf326244c1b5f2459433d4efa1d56e4a283d15ef3a94ef895`
- Kalibrierung, Koeffizienten, Risikobänder, Testmetriken und Apple-/Fiktionsscores:
  unverändert gegenüber `pd-model-v1.0.0`.

## Testresultat

- Frisch entpacktes PD-Offline-Paket: 154 Tests ausgeführt, 148 bestanden und sechs
  wegen der optionalen Autoren-CSV sichtbar übersprungen.
- Vollständiges lokales Projekt: 201 Tests ausgeführt, 200 bestanden und nur der
  bewusst optionale 1,3-GB-Vollhash-Test übersprungen.
- Neu erzeugtes Modell aus `bankruptcy_pd_training_v1.jsonl.gz`: bytegenau identisch
  mit dem v1.0.0-Modellartefakt.

## Zielgrenze

`bankruptcy_pd12m` deckt Chapter 7/11 im Folgejahr ab. Die breitere
`payment_default_pd12m` bleibt `null`, weil dafür keine vollständigen, geprüften Labels
vorliegen. Das Modell ist ein akademisches Forschungswerkzeug und nicht für
automatische Kreditentscheidungen freigegeben.
