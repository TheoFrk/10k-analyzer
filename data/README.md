# Datenablage

Dieser Ordner trennt unveraenderte Quellen, Referenzdaten, abgeleitete Daten,
Trainingsdaten und Release-Pakete. Sehr grosse Roh-, Trainings- und Transferdateien
werden nicht im Git-Repository versioniert. Ihre echten Download-Adressen,
Groessen, Hashes und vorgesehenen Installationspfade stehen in
[`catalog/assets.json`](catalog/assets.json).

## Ordner

```text
data/
├── catalog/                         versionierter Asset-Katalog und Pruefsummen
├── raw/
│   ├── 10k/zenodo-17121948/         firm_years*.json
│   ├── sec/2026-08-07/              unveraenderter SEC-Bulk-Snapshot
│   └── pd/
│       ├── american-bankruptcy-v1/  optionale Autoren-CSV fuer Audit/Neuaufbau
│       └── lopucki/                  optionales lokales BRD-Quellarchiv
├── reference/
│   ├── aaer/                        AAER-Labels
│   └── loughran_mcdonald/           Woerterbuch fuer akademische Forschung
├── processed/
│   ├── 10k/                         portable JSONL-Gzip-Shards
│   └── sec/
│       ├── credit_events/2026-08-07/
│       └── credit_event_documents/2026-08-07/
├── training/
│   └── pd/                           eine zielbezogene PD-Trainingsdatei
└── releases/
    └── <tag>/                        lokal geladene GitHub-Release-Assets
```

Grosse Dateien unter `raw`, `processed/10k`, `training` und `releases` werden von
Git ignoriert. Kleine autoritative Referenzdateien, SEC-Ergebnisbundles, Manifeste
und Pruefsummen bleiben versioniert und direkt pruefbar. Komplette Offline-Pakete
liegen zusaetzlich in den im Katalog genannten GitHub Releases.

Ein eigenes grosses Asset kann ohne Laden in den Arbeitsspeicher geteilt, geprüft
und wieder zusammengesetzt werden:

```bash
python3 analyzer.py files split QUELLE out/release-parts
python3 analyzer.py files verify out/release-parts/DATEINAME.parts.json
python3 analyzer.py files join out/release-parts/DATEINAME.parts.json AUSGABE
```

Das Manifest pinnt Dateiname, Gesamtgröße, Gesamthash sowie Größe und SHA-256 jedes
Teils. Teile gehören in GitHub Releases, nicht als große Binärobjekte in normale
Commits. Die vorhandenen 5-GB-Zenodo-Rohdaten bleiben beim Originalanbieter.

## Zielpfade

| Datei oder Datenart | Vorgesehener Pfad |
|---|---|
| `firm_years.json`, `firm_years_labels.json` | `raw/10k/zenodo-17121948/` |
| `sec_submissions_2026-08-07.zip` | `raw/sec/2026-08-07/` |
| `american_bankruptcy_dataset.csv` | `raw/pd/american-bankruptcy-v1/` |
| `lopucki_brd_2023-01-12.zip` | `raw/pd/lopucki/` |
| `aaer_mark5.csv` | `reference/aaer/` |
| `Loughran-McDonald_MasterDictionary_1993-2025.csv` | `reference/loughran_mcdonald/` |
| portable 10-K-Shards | `processed/10k/portable_full/` |
| SEC-Kandidaten | `processed/sec/credit_events/2026-08-07/` |
| SEC-Belegdokumente | `processed/sec/credit_event_documents/2026-08-07/` |
| `bankruptcy_pd_training_v1.jsonl.gz` | `training/pd/` |
| heruntergeladene Release-Dateien | `releases/<tag>/` |

## Integritaet

Vor dem Entpacken oder Verarbeiten ist stets SHA-256 zu vergleichen. Unter
PowerShell beispielsweise:

```powershell
Get-FileHash .\data\training\pd\bankruptcy_pd_training_v1.jsonl.gz -Algorithm SHA256
Get-Content .\data\training\pd\bankruptcy_pd_training_v1.jsonl.gz.sha256
```

Der erwartete Hash der einzelnen PD-Trainingsdatei ist
`9226a9749ae7d1349eaacfd79b090bad84b4286a5e459036aabc1ef002fc8d51`.
Die Trainingsdatei gehoert ausschliesslich zum Chapter-7/11-Insolvenz-Target. AAER,
ungepruefte SEC-Kandidaten und das Loughran-McDonald-Woerterbuch werden nicht zu
einer fachlich unklaren Universaldatei vermischt.

Das Loughran-McDonald-Woerterbuch ist hier nur fuer das akademische
Forschungsprojekt vorgesehen. Die Nutzungs- und Attributionshinweise aller Quellen
stehen in [`../THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md).
