# MD&A-Einzelfilinganalyse v1.0.0

**Dokumentationsstand:** 10. August 2026<br>
**Analyse-ID:** `descriptive_mda_text_analysis_v1`<br>
**Verteilung:** aktueller Repository-Checkout beziehungsweise GitHub
**Code → Download ZIP** vom Branch `agent/reorganize-project` / PR #4; kein neues
Release-ZIP und kein stillschweigend vorausgesetzter Merge nach `main`

## Ergebnis

Diese Version ergänzt eine reproduzierbare Analyse eines einzelnen 10-K-MD&A. Der
Standardlauf ist offline, verwendet nur die Python-Standardbibliothek und liefert
absolute Merkmalsgruppen A–D sowie ergänzende Satzstruktur- und Themensignale.
Der dokumentierte Einsatz ist das akademische Forschungsprojekt, nicht eine
kommerzielle oder produktive Kreditentscheidung.

Mitgelieferte feste Beispiele:

- echtes Apple-FY2024-MD&A aus dem SEC Form 10-K;
- `fictional_clear_request.json`;
- `fictional_layered_request.json`;
- `fictional_explicit_distress_request.json`;
- `expected_results.json` mit Dokumenthashes und exakten Regressionswerten.

```bash
python3 analyzer.py 10k analyze \
  examples/mda_analysis/apple_2024_request.json \
  --human
```

## Fachlicher Umfang

Enthalten sind:

- A: Umfang und Spezifität;
- B: Lesbarkeitsproxies;
- C: Loughran-McDonald-Ton;
- D: transparente rhetorische Proxys;
- ergänzende Satzlänge, Semikolons und Klammerung;
- richtungslose Suchhinweise zu acht Offenlegungsthemen;
- verständliche Human-Ausgabe mit deutschen Kategorie-, Richtungs-,
  Zeithorizont- und Prüfstatuslabels;
- bis zu 24 lokal ausgewählte Klartextpassagen mit höchstens 1.200 Zeichen je
  Passage.

Nicht enthalten sind:

- relative Merkmale E aus Eigenhistorie oder Peervergleich;
- Metadatenmerkmale F;
- ein auf AAER gelernter Klassifikator oder eine AAER-/Fraud-Wahrscheinlichkeit;
- eine Textkomponente der separat kalibrierten Chapter-7/11-Insolvenz-PD;
- eine breitere Zahlungsausfall-PD oder Kreditentscheidung.

Die sichtbaren formalen Filter bedeuten nur „mindestens 200 erkannte Tokens“ und
„kein Amendment“. Sie sind kein Risikosignal.

## Optionaler LLM-Zweitleser

Der Onlinepfad ist nur über `--send-text-to-openai` aktiv und fest auf
`gpt-5.6-luna` begrenzt. Übertragen werden ausschließlich eine feste Aufgabe und bis
zu 24 ausgewählte Passagen mit höchstens 1.200 Zeichen, jeweils nur mit ID und Text;
Auswahlgründe, Zeichenpositionen, Dokumentname, CIK, Daten, URL und Hashes bleiben
lokal. Kurze oder signalreiche Texte können durch diese
Auswahl trotzdem weitgehend oder nahezu vollständig abgedeckt werden.

Der Request verwendet ein geschlossenes Antwortschema; der Prompt fordert höchstens
acht Themen und der lokale Validator verwirft mehr als zwölf. Weitere Grenzen sind
2.500 Output-Tokens, keine Tools, kein Gesprächsverlauf und `store: false`. Letzteres ist
keine Zero-Data-Retention-Zusage; normale API-Datenkontrollen und Prompt-Caching
können weiterhin gelten und müssen organisatorisch geprüft werden.

Luna darf ausschließlich Themen mit Kategorie, Richtung, Zeithorizont, Passage-ID
und exaktem Originalzitat ausgeben. Frei generierte Zusammenfassungen, Erklärungen,
PDs, Wahrscheinlichkeiten, Fraud-/Betrugsaussagen, Risikoklassen,
Kreditentscheidungen sowie ungebundene Insolvenz-/Defaultbehauptungen sind im
Provider-Schema nicht zulässig. Nach lokaler Zitatbindung erzeugt Python die
deutschen Erklärungen, Grenzen und Governance-Flags aus festen Vorlagen. Diese
Prüfungen ersetzen keinen Human Review.

Der Providervertrag ist als `mda_evidence_prompt_v2` und LLM-Schema-Version `2`
gepinnt.

Der Schlüssel kommt aus `OPENAI_API_KEY`. Nur auf POSIX ist alternativ die externe
Standarddatei `~/.config/10k-analyzer/openai.env` zulässig; unter macOS beispielsweise
`/Users/<benutzername>/.config/10k-analyzer/openai.env`. Ein abweichender absoluter
Pfad kann über `TENK_OPENAI_ENV_FILE` gesetzt werden. POSIX-Dateien müssen Rechte
`0600` haben. Unter Windows ist ausschließlich die Sitzungsvariable vorgesehen.
Projektlokale `.env`- oder `.env.local`-Dateien werden nicht gelesen.

## Offline-Replay

Die vollständige JSON-Ausgabe eines Live-Laufs ist direkt replaybar:

```bash
python3 analyzer.py 10k analyze request.json \
  --send-text-to-openai > out/live-result.json
python3 analyzer.py 10k analyze request.json \
  --llm-response out/live-result.json --human
```

Beim Replay werden Dokumenthash, geschlossenes Schema, Passage-IDs und Zitate gegen
den lokal neu aufgebauten Text geprüft. Zulässig sind nur das exakte rohe
Evidence-only-Schema oder eine vollständige Analyzer-Gesamtausgabe; alleinstehende
angereicherte oder hybride Antworten werden abgelehnt. Es erfolgt kein
Provideraufruf.

## Tests und Verteilung

Die aktuelle Repository-Suite enthält automatisierte Core-, ML-, Integritäts- und
Erwartungswerttests. Die endgültige Test- und Skip-Zahl hängt vom freigegebenen
ML-Lock und den lokal installierten großen Datenassets ab; der Release-Push
dokumentiert den finalen Gesamtlauf separat.

Die historischen Assets `data-2026-08-07`, `pd-model-v1.0.0` und
`pd-model-v1.1.0` bleiben unverändert. Für diese MD&A-Version wird kein neues
Release-ZIP erzeugt. Aktueller Code und Beispiele werden per Repository-ZIP oder
Checkout übertragen; große Datenassets werden bei Bedarf separat ergänzt und anhand
ihrer bestehenden SHA-256-Sidecars geprüft.
