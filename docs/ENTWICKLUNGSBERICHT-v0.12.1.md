# Lüftungsassistent v0.12.1 · Übergabe zur unabhängigen Prüfung

**Stand 29. November 2026.** Grundlage ist das bereitgestellte vollständige v0.12.0-Archiv. Das ZIP enthält die installierbare Integration unter `custom_components/lueftungsberater`, die Geodatenbank, alle Tests, die CI-Konfiguration und die Dokumentation.

## Update einer vorhandenen Installation

1. Erstelle ein normales Home-Assistant-Backup.
2. Entpacke das ZIP. Ersetze **den Integrationsordner** unter `/config/custom_components/lueftungsberater` durch den gleichnamigen Ordner aus dem Paket. Kopiere den gesamten Ordner einschließlich `assets`, `translations` und `frontend`.
3. Starte Home Assistant neu und öffne das Dashboard erneut. Die Kartenressource erhält die Versionskennung `0.12.1`. Bei einem lange geöffneten Dashboard genügt in der Regel ein Neuladen.
4. Räume, Sensorzuordnungen, bestehende Karten und Automationen verwenden ihre bisherigen Einträge. Wer das technische Attribut `http_polling` selbst verwendet hat, findet seinen Inhalt jetzt im Diagnoseexport des Integrationseintrags.

## Die fünf Review-Punkte

| Punkt | Umsetzung und Prüfnachweis |
| --- | --- |
| NINA im Event-Loop | Regionale Kandidatensuche, Kreisgeometrien, Punktprüfung und die geografische Zuordnung einzelner CAP-Info-Blöcke laufen über den HA-Executor. Die abschließende Geometrie-/CAP-Verarbeitung ist pro HA-Instanz auf zwei gleichzeitige Vorgänge begrenzt. Regionale Vorauswahl, bundesweiter Fallback, Detailcache und HTTP-Begrenzung bleiben aktiv. Der Regressionstest verfolgt echte Regionszugriffe aus drei Warnungen über 57 verschiedene Codes. |
| SQLite-Verbindungen | Beide lokalen Lesewege verwenden `contextlib.closing`. Nach erfolgreicher Abfrage und nach einer ausgelösten SQLite-Exception wird am echten Handle geprüft, dass keine Abfrage mehr möglich ist. Der Geometrie-Cache behält seine Grenze von 48 Einträgen. |
| Testabhängiger Import | `warning_policy.py` importiert das Warnmodul regulär relativ. Die isolierten Tests richten ihren eigenen Paketkontext ein. Import und Pfadauflösung für die Tests stehen unter `tests/`. |
| Hardware-Hub | Identifikatoren aus v0.11.7 wurden mit dem Quellstand bei Entfernung in v0.11.8 abgeglichen. Die Migration läuft für lokale Einträge über die offiziellen Geräte-, Entitäts- und Config-Entry-APIs. Beim Umhängen setzt sie zuerst die Subentry-Zuordnung überlebender Entitäten um. Damit erfasst die anschließende HA-Bereinigung diese Entitäten nicht. Der Registry-Test deckt eine zweite Ausführung, aktive Räume, Historien, gleiche Anzeigenamen und ein fremdes ESPHome-Gerät ab. |
| HTTP-Statistiken | `async_get_config_entry_diagnostics` liest die für den Eintrag vorhandenen Zähler und Zeitstempel. Sensible Fehlerdetails werden maskiert. Der Exporttest zählt Netzwerkaufrufe. Der Recorder-Test fragt die tatsächliche Anzahl der Zustandszeilen in einer SQLite-Testdatenbank ab. |

Der alte Subentry-Typ hieß `station`. Geräte führten Kennungen der Form `(lueftungsberater, station:<hardware_id>)` oder `(lueftungsberater, <entry_id>:hardware_master)`. Sensoren verwendeten die Stations-Subentry-ID plus `_co2`, `_temperature`, `_humidity`, `_rssi`, `_hops`, `_latency` oder `_retries`. Der Binärsensor verwendete `_online`. Zu den alten Stationsfeldern gehörten etwa `hardware_id`, `hardware_role`, `hardware_master_subentry_id`, `hardware_room_id`, `hardware_connection_type`, `hardware_device_id` und die `hardware_direct_*_entity`-Verweise. Die Migration entfernt die ehemaligen Stations-Subentries einschließlich ihrer eigenen Daten. Sie nutzt Anzeigenamen und referenzierte ESPHome-Geräte nicht als Löschkriterium. Geräte mit anderer Verwendung oder uneindeutiger Herkunft werden beibehalten.

Historische Quellen und HA-Entwicklerdokumentation: [v0.11.7](https://github.com/svemmiii/lueftungsberater/tree/v0.11.7/custom_components/lueftungsberater), [Entfernung in v0.11.8](https://github.com/svemmiii/lueftungsberater/commit/5addfc3), [blockierende Arbeiten](https://developers.home-assistant.io/docs/asyncio_blocking_operations/), [Diagnoseexport](https://developers.home-assistant.io/docs/core/integration/diagnostics/), [native Übersetzungen](https://developers.home-assistant.io/docs/internationalization/core/).

## Karten, Auswertung und Übersetzungen

- **Historie.** Der Live-Zustand zeigt den neuesten verfügbaren Stand. Maus, Klick und Touch setzen einen historischen Zeitpunkt. Der rechte Rand und fünf Minuten Inaktivität setzen die Auswahl zurück. Die manuelle Einstellung für Einzelwerte ist vom temporären Einblenden getrennt. Bei schnellen Zeitraumwechseln verwirft die Karte überholte Antworten. Der letzte gewählte Zeitraum zeichnet auch dann neu, wenn das Auswahlfeld fokussiert bleibt.
- **Karteneditor.** Klein, Mittel und Groß verwenden weiterhin die gespeicherten YAML-Werte `compact`, `normal` und `detailed`. Die Vorschau verändert die Deckkraft einer eigenen Hintergrundfläche. Beim Verschieben des Reglers bleiben Bedienelement und Karteninhalt im DOM erhalten.
- **Warnungen.** Eine zusätzlich ausgegebene Einordnung pro Originalmeldung nutzt dieselben geprüften Orts-, Zeit-, Böen- und Schließinformationen wie die vorhandene Warnungsbewertung. Meldungen werden einzeln als Information, lüftungsrelevant, künftig sperrend, aktiv sperrend oder uneindeutig erläutert. Die zum Hardlock führenden Entscheidungen und die fünfminütige Mindestsitzung samt 15-%-Ausnahme werden vom vorhandenen Regelwerk getroffen. `engine.py` und `warning_language.py` stimmen bytegenau mit dem Ausgangsarchiv überein.
- **Sprachen.** Die drei mitgelieferten Dateien enthalten jeweils 922 Textwerte einschließlich 561 Schlüsseln unter `common`. Native HA-Formulare verwenden die entsprechenden Abschnitts- und Feldpfade. Integrationsseitige Meldungen verwenden benannte Platzhalter. Der Kartenstart verwendet ein aus der englischen Datei erzeugtes Modul. Die übrigen Kartentexte lädt der angemeldete Browser aus dem Profilpaket über den lokalen HA-WebSocket. Sprachen ändern die Darstellung der vorhandenen Entscheidung. Informationen zu Entitätsnamen, Alt-Peers und Notify-Zielen stehen in der [Übersetzungsanleitung](UEBERSETZEN.md).
- **Nachweis für weitere Sprachen.** Der Python-Test schreibt `fr.json` und `fr-CA.json` nur in ein temporäres Übersetzungsverzeichnis. Er prüft die regionale Variante, einen fehlerhaften Platzhalter mit Rückfall auf Französisch, Englisch bei fehlendem Schlüssel und mehrere parallele Profile. Der JavaScript-Test fordert ein erst zur Laufzeit verfügbares Profil an, simuliert zwei gleichzeitige Nutzer und überprüft die Zusammenlegung gleicher Anfragen. Chromium wechselt zwei offene Karten auf unterschiedliche Sprachen.

## Automatisierte Prüfung

| Prüfung | Ergebnis |
| --- | --- |
| Referenz v0.12.0, Python 3.14.10, HA 2026.9.0 | 10.445 Tests bestanden, 163,36 s |
| Referenz v0.12.0, Node | Alle 26 vorhandenen Frontend-Testprogramme bestanden |
| v0.12.1, HA 2026.6.0, Mindestversion | 10.462 Tests bestanden |
| v0.12.1, HA 2026.9.0, festgelegter CI-Stand | 10.462 Tests bestanden |
| v0.12.1, HA 2026.10.4 | 10.462 Tests bestanden |
| v0.12.1, HA 2026.11.0, echte Core-Instanz mit temporärer Konfiguration | Einrichtungsmenü, lokales Formular, Setup, Migration 1.15 → 1.16, native Formularübersetzungen, drei Kartenpakete und Entladen bestanden |
| v0.12.1, Node und statische Prüfung | Alle 27 Frontend-Testprogramme bestanden. JavaScript-Syntax, kritische Ruff-Regeln, Sprachpaketprüfung und reproduzierbarer englischer Fallback bestanden |
| Chromium 158.0.8127.0 | Zeitraumwechsel 6 h → 24 h → 7 Tage → 30 Tage, schnelle Folgewechsel, Hover, Klick, Touch-Ereignisse, Zeitablauf, Browser-Neuladen, getrennte Karten, Sprachwechsel und als Text dargestellte Sonderzeichen bestanden |
| Hintergrundvorschau | Vier Theme-Hintergründe, jeweils bei 0, 37 und 100 Prozent. Die berechnete Deckkraft der Fläche, unveränderte Deckkraft des Karteninhalts und die DOM-Identität von Regler und Vorschau wurden geprüft |

**Während der Entwicklung behoben.** Frühere Testläufe zeigten abweichende Uhrzeitdarstellung, eine veränderte deutsche Meldung bei ausgefallenem Fensterkontakt und eine zu früh ausgelöste Registry-Bereinigung beim Umhängen. Der Test für echte bevorstehende Sperren deckte außerdem einen Fall auf, in dem eine allgemeine Interpretationsunsicherheit eine konkret belegte künftige Sperre verdeckte. Ältere Cursor-Tests wurden an die ausdrücklich verlangte Rückkehr zu Live ohne zusätzliche Abfrage angepasst. Die Warnungsuhrzeitprüfung gibt ihr 24-Stunden-Profil nun explizit an. Eine zusätzliche Prüfung deckt die 12-Stunden-Darstellung ab.

**Grenzen der Testläufe.** Bei einem gleichzeitig mit weiteren vollständigen Suiten laufenden Test der Mindestversion blieb eine zeitgesteuerte Vorhersage zunächst auf „nicht verfügbar“. Der vollständige Wiederholungslauf derselben Version bestand. Der verfügbare externe HA-pytest-Helfer für 2026.10.4 lässt sich mit HA 2026.11.0 wegen geänderter interner Logger-Schnittstellen nicht unverändert starten. Für 2026.11.0 wurde deshalb der Core-Test ohne diesen Helfer verwendet. Dabei war die Adaptererkennung des eingeschränkten Testhosts durch eine leere Adapterliste ersetzt. Es gab keinen Lauf auf Svens Raspberry Pi, keinen physischen Touchscreen-Test, keinen mehrtägigen Produktivbetrieb und keinen veröffentlichten GitHub-Actions-, HACS- oder Hassfest-Lauf für dieses ZIP.

## Gemessene Leistung

Zwei frische Linux-Prozesse mit demselben HA-Teststack durchliefen dieselbe lokale NINA-Last. Jeder der acht Durchläufe verarbeitete sechs gleichzeitige Warnungen mit insgesamt 60 verschiedenen, realen Regionsgeometrien aus der mitgelieferten Datenbank. Der erste Durchlauf startete mit leerem Cache. Details und GeoJSON kamen aus einem gezählten HTTP-Testtransport. Die Testgeometrien wurden anhand ihrer komprimierten Größe ausgewählt. Diese Last eignet sich für den Versionsvergleich und bildet weder große Küstenpolygone noch die tatsächliche Häufigkeit an einem Wohnort repräsentativ ab.

| Messgröße | v0.12.0 | v0.12.1 |
| --- | ---: | ---: |
| SQLite-Verbindungsöffnungen im Event-Loop während der 8 Durchläufe | 480 | 0 |
| Zusätzliche Verzögerung des 2-ms-Event-Loop-Takts, Median der Durchlaufmaxima | 17,55 ms | 1,02 ms |
| Größte beobachtete zusätzliche Event-Loop-Verzögerung | 41,03 ms | 5,60 ms |
| Laufzeit je Warnungsgruppe, Median | 19,52 ms | 15,32 ms |
| CPU-Zeit je Warnungsgruppe, Median / Maximum | 18,96 / 43,10 ms | 21,89 / 35,89 ms |
| RSS vor / nach den acht Durchläufen | 119,07 / 144,72 MiB | 118,99 / 120,13 MiB |
| Offene Dateideskriptoren vor / nach den acht Durchläufen | 8 / 146 | 8 / 8 |
| HTTP-Abrufe für sechs Details und sechs Geometrien, alle acht Durchläufe zusammen | 12 | 12 |
| Am Ende belegte Geometrie-Cacheplätze | 48 | 48 |
| Zustandszeilen bei 25 unterschiedlichen HTTP-Zählerständen, sonst identischer Raumsensor¹ | 25 | 1 |

¹ Separater Test mit HA-Recorder und echter In-Memory-SQLite-Datenbank. Gezählt wurden die Zeilen des Raumsensors einschließlich reiner Attributänderungen. Der Diagnoseexport rief den simulierten Anbieter kein weiteres Mal auf.

Der Executor reduziert die Wartezeit im Hauptthread. Der Median der insgesamt verbrauchten CPU-Zeit lag in dieser Last um 2,93 ms höher. Der Vergleich liefert keine typische CPU-Prozentzahl für einen laufenden HA-Server. Eine separate 250-ms-Leerlaufprobe verbrauchte 0,243 bzw. 0,249 ms Prozess-CPU und erlaubt keine belastbare Aussage zum Tagesverbrauch.

Im Browser ergaben **500 unmittelbar aufeinanderfolgende Mausbewegungen einen Detailaufbau im nächsten Animationsframe und null Recorder-Abfragen**. Der Test prüfte außerdem die Bereinigung von Cursor-, Frame-, Hilfs- und Aktualisierungs-Timern beim Entfernen der Karte. Ein 30-Tage-Wechsel kann je nach aktivierten Rohquellen, Hilfssensoren, fehlenden Ankern und wiederverwendbaren Daten mehrere Recorder-Abfragen benötigen. Es gibt dafür keine feste Anzahl und hier keine Messung der Laufzeit gegen eine produktive 30-Tage-Datenbank.

Der zusätzlich belegte, von Python erfasste Speicher für geladene Textkataloge lag bei rund 121,3 KiB für Englisch, 245,2 KiB für Englisch und Deutsch sowie 387,8 KiB für alle drei Pakete zusammen. Die unkomprimierten Kartentexte im kompakten JSON-Format belegten rund 14,6 bis 15,4 kB pro Sprache. HTTP-/WebSocket-Rahmen und Objektverwaltung im Browser sind in diesen Byteangaben nicht enthalten. Langfristige Recorder-Größe, Verschleiß der SD-Karte, Speicher nach Tagen und CPU-Spitzen unter realer Docker-Hintergrundlast wurden nicht gemessen.

## Prüfung wiederholen

Die Python-Testumgebung ist in `.github/workflows/validate.yml` festgelegt. Der reguläre CI-Ablauf prüft alle Sprachdateien, den generierten englischen Fallback und die Regressionstests. Für den separaten Chromium-Test werden Playwright und ein Chromium-Browser benötigt. Dessen Pfad kann über `CHROMIUM_PATH` gewählt werden.

```sh
python -m pytest -q tests
ruff check custom_components tests tools --select F,E9
python tools/validate_translations.py
python tools/build_card_fallback.py --check
for t in tests/frontend*_test.mjs; do node "$t" || exit 1; done
node tests/browser/v0121.cjs
python tools/smoke_homeassistant.py
python tools/benchmark_nina.py /pfad/zum/entpackten/quellstand
```

Der NINA-Vergleich wird für jede Version in einem neuen Prozess ausgeführt. Der native Core-Test verwendet ein frisches, temporäres Konfigurationsverzeichnis. Auf einem isolierten Host ohne Netlink ermöglicht `--isolated-network` denselben Test mit leerer Netzwerkadapterliste.

## Vollständige Dateiliste

Verglichen mit dem bereitgestellten ZIP sind 62 vorhandene Dateien geändert und 17 Dateien hinzugekommen. Alle 180 ursprünglichen Dateipfade sind enthalten.

### Produktivcode und Sprachpakete

| Stand | Pfad |
| --- | --- |
| Geändert | `custom_components/lueftungsberater/__init__.py` |
| Geändert | `custom_components/lueftungsberater/api.py` |
| Geändert | `custom_components/lueftungsberater/auto_providers.py` |
| Geändert | `custom_components/lueftungsberater/config_flow.py` |
| Geändert | `custom_components/lueftungsberater/const.py` |
| Neu | `custom_components/lueftungsberater/diagnostics.py` |
| Geändert | `custom_components/lueftungsberater/entity.py` |
| Neu | `custom_components/lueftungsberater/frontend/english.js` |
| Geändert | `custom_components/lueftungsberater/frontend/lueftungsberater-card.js` |
| Geändert | `custom_components/lueftungsberater/history_support.py` |
| Neu | `custom_components/lueftungsberater/language_packs.py` |
| Geändert | `custom_components/lueftungsberater/localization.py` |
| Geändert | `custom_components/lueftungsberater/manifest.json` |
| Geändert | `custom_components/lueftungsberater/notifications.py` |
| Geändert | `custom_components/lueftungsberater/providers.py` |
| Geändert | `custom_components/lueftungsberater/remote_devices.py` |
| Geändert | `custom_components/lueftungsberater/sensor.py` |
| Neu | `custom_components/lueftungsberater/station_migration.py` |
| Geändert | `custom_components/lueftungsberater/translations/de.json` |
| Geändert | `custom_components/lueftungsberater/translations/en.json` |
| Geändert | `custom_components/lueftungsberater/translations/tr.json` |
| Geändert | `custom_components/lueftungsberater/warning_policy.py` |
| Geändert | `custom_components/lueftungsberater/warning_regions.py` |

### Tests

| Stand | Pfad |
| --- | --- |
| Neu | `tests/browser/v0121.cjs` |
| Neu | `tests/card_source.mjs` |
| Neu | `tests/conftest.py` |
| Geändert | `tests/frontend_cache_test.mjs` |
| Geändert | `tests/frontend_complete4_regressions_test.mjs` |
| Geändert | `tests/frontend_complete5_sorting_test.mjs` |
| Geändert | `tests/frontend_complete6_side_precedence_test.mjs` |
| Geändert | `tests/frontend_fix_v0113_test.mjs` |
| Geändert | `tests/frontend_qol_v0113_test.mjs` |
| Geändert | `tests/frontend_v0114_complete15_history_test.mjs` |
| Geändert | `tests/frontend_v0114_complete16_history_test.mjs` |
| Geändert | `tests/frontend_v0114_complete17_history_test.mjs` |
| Geändert | `tests/frontend_v0114_complete7_missing_default_test.mjs` |
| Geändert | `tests/frontend_v0114_history_test.mjs` |
| Geändert | `tests/frontend_v0114_regressions_test.mjs` |
| Geändert | `tests/frontend_v0116_complete2_axes_period_test.mjs` |
| Geändert | `tests/frontend_v0116_complete3_status_labels_test.mjs` |
| Geändert | `tests/frontend_v0116_complete4_simocode_test.mjs` |
| Geändert | `tests/frontend_v0116_complete5_perf_test.mjs` |
| Geändert | `tests/frontend_v0116_complete6_growth_outages_test.mjs` |
| Geändert | `tests/frontend_v0116_complete7_long_outage_scales_test.mjs` |
| Geändert | `tests/frontend_v0116_complete8_outage_context_test.mjs` |
| Geändert | `tests/frontend_v0116_history_test.mjs` |
| Geändert | `tests/frontend_v0117_weather_cached_test.mjs` |
| Geändert | `tests/frontend_v0119_warning_test.mjs` |
| Geändert | `tests/frontend_v0120_action_lamp_test.mjs` |
| Geändert | `tests/frontend_v0120_remote_polling_test.mjs` |
| Geändert | `tests/frontend_v0120_window_outage_legacy_remote_test.mjs` |
| Geändert | `tests/frontend_v0120_window_outage_remote_reason_test.mjs` |
| Neu | `tests/frontend_v0121_profiles_test.mjs` |
| Neu | `tests/integration_modules.py` |
| Geändert | `tests/test_auto_providers.py` |
| Geändert | `tests/test_fix_v0113_standalone.py` |
| Geändert | `tests/test_lifecycle_hardening.py` |
| Geändert | `tests/test_provider_location_regressions.py` |
| Geändert | `tests/test_qol_v0113_standalone.py` |
| Geändert | `tests/test_room_upgrade_integrity.py` |
| Geändert | `tests/test_v0114_complete2_pure.py` |
| Geändert | `tests/test_v0114_complete3_safety_pure.py` |
| Geändert | `tests/test_v0114_history_pure.py` |
| Geändert | `tests/test_v0119_warning_scopes_pure.py` |
| Neu | `tests/test_v0121_languages.py` |
| Neu | `tests/test_v0121_review.py` |

### Prüfwerkzeuge und CI

| Stand | Pfad |
| --- | --- |
| Geändert | `.github/workflows/validate.yml` |
| Neu | `tools/benchmark_nina.py` |
| Neu | `tools/build_card_fallback.py` |
| Neu | `tools/smoke_homeassistant.py` |
| Neu | `tools/validate_translations.py` |

### Dokumentation

| Stand | Pfad |
| --- | --- |
| Geändert | `CHANGELOG.md` |
| Geändert | `README.md` |
| Geändert | `docs/DASHBOARD.md` |
| Neu | `docs/ENTWICKLUNGSBERICHT-v0.12.1.md` |
| Geändert | `docs/FEHLERBEHEBUNG.md` |
| Geändert | `docs/HISTORIE.md` |
| Neu | `docs/UEBERSETZEN.md` |
| Geändert | `docs/WARNUNGEN.md` |


## Nachprüfung der fünf Restpunkte (weiterhin v0.12.1)

Dieser Abschnitt dokumentiert die Änderungen gegenüber dem erneut eingereichten v0.12.1-Archiv; die obigen Messergebnisse und Testzahlen beziehen sich weiterhin auf dessen ursprünglichen Entwicklungsstand, nicht auf einen erneuten vollständigen HA-Lauf.

| Restpunkt | Korrektur / Ergebnis |
| --- | --- |
| Historiencursor | Der bestehende kleine DOM-Aktualisierungspfad für Cursor, Achsenmarker, Einzelwerte und Chevron wird auch beim Zurücksetzen zu Live verwendet. Vollständiges Neuzeichnen darf weiter auf das Ende der Interaktion warten. Keine zusätzlichen Recorder-Abfragen, keine Änderung der gespeicherten manuellen Auswahl. |
| Persönliche Zeitzone | Browser sendet die effektive IANA-Anzeigezone, Cache-Schlüssel berücksichtigt diese. Der WebSocket löst sie asynchron auf und übergibt sie ausschließlich an die Textformatierung. Source-Offsets, angeforderte Nachtendzeit und fachliche Zeitvergleiche bleiben unverändert. Ohne gültige Zone oder bei naiven Alt-Zeitstempeln bleibt die bisherige Darstellung erhalten. |
| Theme-Hintergrund | Die Hintergrundebene verwendet dieselbe CSS-Variablenkaskade wie die native HA-Karte (`--ha-card-background`, `--card-background-color`, `white`). Keine künstliche undurchsichtige Ebene unter transparenten Hintergründen. Sicherheitskopf und Vordergrund bleiben unverändert. Referenz: https://github.com/home-assistant/frontend/blob/dev/src/components/ha-card.ts |
| Warnungen | Eine reine, explizit als Information klassifizierte amtliche Meldung unterdrückt eine separate Entwarnung nicht mehr. Die Entwarnung bleibt wie bisher auf die ausgeklappte Karte beschränkt. Hardlock, relevante, bevorstehende, uneindeutige und nicht klassifizierte ältere Meldungen unterdrücken sie weiterhin. Zusammenfassende Informationen werden nur dann dedupliziert, wenn die betreffende Meldung tatsächlich sichtbar ist. Backend, Warnungsbewertung und Freigabe bleiben unverändert. |
| CI | Workflow-YAML und Metadaten lokal geprüft. Vollständige Hassfest-/HACS-/GitHub-Actions-Läufe sind hier nicht möglich (kein GitHub-Workflow-Lauf gestartet, kein Docker-/HA-2026.6+-Teststack, Paketregistry-Netzwerk nicht verfügbar). Keine Veröffentlichung oder Änderung an einem entfernten Repository vorgenommen. |

### Erneut ausgeführte Prüfungen

- Alle 27 Node-Testprogramme, Sprachpaketvalidierung, generierter Fallback, Python- und JavaScript-Syntax: bestanden.
- 8.924 unabhängige Python-Tests bestanden. Zwei Tests fehlgeschlagen ausschließlich beim Import von `homeassistant`; drei weitere Testmodule konnten ohne HA nicht gesammelt werden. Die neuen echten WebSocket-Regressionstests sind enthalten, aber hier nicht ausführbar.
- Isolierter Python-Renderertest mit echten Sprachpaketen, ZoneInfo und nur einem Ersatz für HA's Default-Zone-Accessor: 12 Kombinationen von Sprache/Anzeigezone, unveränderte Nachtentscheidung, Start-/End-/Grenzzeiten, 12-Stunden-Format und naive Alt-Zeitstempel bestanden.
- Isolierter Chromium-Test (Python-Playwright, echter Browser, eingebettete Original-JavaScript-Module, simuliertes HA und Browser-Speicher): vier Kombinationen von ausgeklappter/eingeklappter Karte und fokussierter/nicht fokussierter Zeitraumwahl nach tatsächlichem Timer-Ablauf, DOM-Identität, Live-Details sowie 15 Theme-/Deckkraft-Kombinationen bestanden. Keine Browserfehler. Der vollständige mitgelieferte Node-Playwright-Test ist um Regressionen erweitert, konnte hier wegen fehlendem Node-Playwright und gesperrtem lokalen HTTP-Zugriff nicht unverändert ausgeführt werden. Kein Test des persönlichen Themes in einer echten HA-Oberfläche.

Die Versionsnummer bleibt 0.12.1. Keine Änderungen an Engine, Lüftungssitzungen, Warnungsregeln, Konfigurationsmigration oder Geodatenbank.
