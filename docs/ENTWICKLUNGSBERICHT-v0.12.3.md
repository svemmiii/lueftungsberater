# Lüftungsassistent v0.12.3 Alpha · Korrekturen und Abnahme nach RECHECK

**15. Dezember 2026 · Private Prüfung. Kein Push, keine Veröffentlichung.**

Der optionale Sensor „Lüftung“ meldet in zwei tatsächlich gestarteten HA-Testräumen vor und nach Update und Neustart **geschlossen → Lüftung läuft → geschlossen**. Die CO₂-Mindestzeit läuft bei fehlender Beobachtung nicht weiter. Bei unklarer Kontaktidentität bleibt die bestätigte Historie erhalten, während eine neue Öffnung ihre eigene Messzeit erhält.

## Grundlage

Ausgangspunkt war ausschließlich `lueftungsassistent_v0.12.3_COMPLETE_RECHECK_044cce6a.zip`. Die 4.878.949 Bytes und 253 Dateien sind über die vollständige SHA-256 `044cce6a35c90517c48793f9337e96c5bcf2d835fc07c7ae69f0ea43bd70a318` dem beauftragten COMPLETE(9) zugeordnet. Ältere Stände dienten als Vergleich und für die Migrationstests. Die Integration bleibt auf 0.12.3, HA ab 2026.6.0. Es ist keine neue Konfiguration vorgesehen.

## Die 13 Befunde

| Nr. | Vorher | Korrektur und Kontrolle |
| --- | --- | --- |
| 1 | Der aktivierte Statussensor blieb nach dem Update auf `unavailable`. | Im Getter entfiel ausschließlich der Zugriff auf `has_covers`. Ohne Tracker oder bei `data_status == "unavailable"` liefert er `None`, sonst `airing` oder `closed`. Binärkontakt und Dachfenster durchliefen beide vollständigen Zustandszyklen. |
| 2 | Bei Kontaktverlust oder HA-Stillstand konnte der Hauptsensor zu früh zum Schließen raten. | Die CO₂-Entscheidung verwendet die bestätigte Dauer und den nachgewiesenen Meilenstein der zugehörigen Sitzung. 299, 300 und 301 Sekunden wurden mit und ohne Lücke geprüft. Die 15-%-Ausnahme, Schutzprioritäten und bestehende Übergangszeiten gelten weiter. |
| 3 | Alte Speicherstände konnten die Öffnungszeit von A auf B übertragen. | Der Tracker prüft vorhandene Mitgliedsdaten und belegbare Einzelkontakt-Kontinuität. Bei einem unbelegten Wechsel beginnt die Messung mit der aktuellen Beobachtung. Frühere bestätigte Zeiten bleiben erhalten. Umbenennung mit identischer Registry-Zuordnung, Austausch und Mehrfachkontakte wurden getrennt geprüft. |
| 4 | Verspätete GPS-Daten konnten neuere verdrängen. Beim Start ging ein noch gültiger gehaltener Standort verloren. | Pro ausgewähltem Tracker gilt die letzte akzeptierte Messzeit. Wiederholte und ältere explizite Messungen verlängern die Frist nicht. Geprüft wurden Trackerwechsel und 29:59, 30:00 und 30:01 Minuten seit Messung. |
| 5 | Verfrühte oder widersprüchliche Entwarnungen konnten eine Warnung aufheben. | Nachrichtentyp, Referenzlisten, Absender, ID, Sendezeit und Wirksamkeit werden auch ohne Fläche geprüft. Eindeutige Mehrfachreferenzen sind möglich. Eine unsichere Aufhebung beseitigt keine bestätigte Meldung. Die normale Gültigkeitsfrist bleibt bestehen. |
| 6 | Ein fremdes CAP-Detail konnte einen belegten lokalen Atom-Treffer verdrängen. | Erst die Zuordnung zum Eintrag prüfen, dann präzisieren oder ausschließen. Eine beliebige Atom-URL ist keine CAP-ID. Bei einem Widerspruch bleibt die lokale Warnung mit Störungshinweis erhalten. Der Wind-Test mit 110 km/h behält seine Schließentscheidung. |
| 7 | Fehlerseiten mit HTTP 200 blockierten die Erholung. | Erfolgs-Cache erst nach Prüfung von XML, CAP-Struktur und Zuordnung. Nach HTML, defektem XML, falschem Detail oder Transportfehler ist ein neuer Versuch im bestehenden Abrufplan möglich. Der 60-Sekunden-Test prüft die tatsächliche Erholung. |
| 8 | Die letzte Variante eines Duplikats bestimmte den Schutz. | Gleiche Inhalte erscheinen einmal. Abweichende Varianten werden reihenfolgeunabhängig zusammengeführt, unauflösbare Konflikte als unsicher gemeldet. Die belegte örtliche Schließanweisung blieb in beiden Reihenfolgen erhalten. |
| 9 | Der Ausfall von B holte eine wirksam beendete Warnung A aus dem Speicher zurück. | Die Verarbeitung reicht exakt beendete Identitäten an Abruf- und Speicherlogik weiter. A bleibt aufgehoben, ein anderer belegter Schutzgrund und die Störung von B bleiben sichtbar. Gegenprobe ohne gültige Aufhebung und mit Neustart. |
| 10 | Eine zuvor erfolgreiche Zuordnung konnte nach einem Editionswechsel stehen bleiben. | Nach erfolgreichem Wechsel erfolgt ein lokaler Abgleich mit den letzten verfügbaren Feed- und Detaildaten der aktuellen Standortgeneration. Zwei simulierte Editionen prüften beide Richtungen. Ein alter Standort darf kein neues Ergebnis überschreiben. Es gab keinen zusätzlichen Feedabruf für den Wechsel. |
| 11 | Der offene Instanzdialog zeigte teils veraltete Empfehlungen und Fensterlagen. | Bei fehlender Gruppe oder entzogenem Zugriff schließt der Dialog. Ist dieselbe Gruppe nicht erreichbar, erscheint die Störung gelb und punktiert unterstrichen. Ein geöffneter einzelner Raum bleibt bei einem bloßen Verbindungsfehler mit Ausfallhinweis sichtbar. Bei bestätigtem Wegfall oder Rechteentzug wird er geschlossen. |
| 12 | Auf schmalen Karten verschwand Text zwischen den Symbolen. | Die tatsächlich verfügbare Breite steuert Umbruch und Anordnung. Geprüft wurden Textfläche, Überschneidungen, horizontaler Überlauf, Fensterknopf, Maus und Touch. Der Knopf öffnet und schließt die Details, ohne ein Fenster anzusteuern. |
| 13 | Prognose und aktueller Radarregen waren mit dem falschen lokalen Kontakt verlinkt. | Rohwert des lokalen Kontakts, aktuelle Regenbewertung und Prognose führen getrennte Quellen. Ausfälle erscheinen separat. Nur eine passende vorhandene lokale Entität erhält einen Link. Die fachliche Regenpriorität und die lokale Trennung von Remote-Daten bleiben erhalten. |

## Ergebnisse vor und nach der Korrektur

Die Zahl vor dem Schrägstrich gibt die bestandenen Prüfungen an. Die alte Projektsuite ist aus dem protokollierten RECHECK-Lauf bekannt. Die neuen Befunde wurden zusätzlich auf dessen unverändertem Code reproduziert. Mehrere Negativfälle betreffen denselben Defekt.

| Prüfung | RECHECK | Diese Ausgabe |
| --- | ---: | ---: |
| Bisherige Python-Tests einschließlich privatem historischem Vergleich, je Testversion | 10.939 / 10.939 | 10.939 / 10.939 |
| Neue Python-Projekttests, einmalige Gegenprobe auf RECHECK | 47 / 125 | 125 / 125 je Testversion |
| Unabhängige neue Python-Abnahme, je Testversion | 28 / 55 | 55 / 55 |
| Zwei separat gestartete Ausfall- und Wiederkehrzyklen, je Testversion | 0 / 2 | 2 / 2 |
| Frühere ergänzende LOCALGEO-Prüfungen, je Testversion | 45 / 45 | 45 / 45 |
| Unabhängige neue Browserkriterien | 6 / 13 | 13 / 13 |
| Aktivierte Statussensoren in HA 2026.12.2, zwei Räume | nach Update nicht verfügbar | alle drei Phasen korrekt |

### Testmatrix

| Home Assistant | pytest-homeassistant-custom-component | Python-Projektfälle | Separat geprüfte Fälle |
| --- | --- | ---: | ---: |
| 2026.6.0 | 0.13.336 | 11.064 bestanden | 55 + 2 + 45 |
| 2026.9.0 | 0.13.363 | 11.064 bestanden | 55 + 2 + 45 |
| 2026.10.4 | 0.13.375 | 11.064 bestanden | 55 + 2 + 45 |
| Gesamt | Python 3.14.11, pytest 9.0.3 | **33.192 bestanden** | **306 bestanden** |

- Hinzu kommen neun Wiederholungsläufe mit je 171 Prüfungen für Fensterereignisse, Remote-Werte, verzögerte HTTP-Starts, Parallelität und Warnungsprioritäten. Weitere 27 Prüfungen untersuchten gespeicherte Einzelkontakte. Die Wiederholungen sind in den Summen nicht enthalten.
- Die Vergleichsreihe zum Empfehlungs-Binärsensor ergab unverändert 17.218 Mal ein und 7.782 Mal aus. Der Ergebnisvergleich der 50.400 zeitabhängigen Auswertungen stimmt ebenfalls überein. Das prüft den festgelegten Vergleichssatz. Die gezielt korrigierten Abweichungen werden separat getestet.
- Chromium 158.0.8127.0 und Node. 29 JavaScript-Tests, 5 Browserprogramme im Projekt, 4 frühere und 2 neue externe Browserprogramme. Die bisherigen 3.456 Layout-, 2.400 Stil- und 432 zusätzlichen Textstilprüfungen liefen erfolgreich. Die unabhängige Kontaktmatrix enthält 120 Fälle.
- 486 zusätzliche Messungen auf Raumkarte und Übersicht bei tatsächlichen Breiten von 180, 200, 220, 240, 260, 280, 320, 375 und 600 Pixeln, einschließlich langer Namen, Zusatzsymbolen, Fehlerzuständen, hellem und dunklem Design und allen drei mitgelieferten Sprachen. Die schmalste gemessene Textfläche hatte 118 Pixel. Neun Touch-/Mauspaare schalteten die Details ohne Gerätesteuerung. Wiederherstellung im Browserprofil, Verlauf, Tastatur, Remote-Ausfall und Rechteentzug waren Teil der Prüfungen.
- Die Meldungsmarkierung wurde auf `rgb(249, 199, 79)` und punktierte Unterstreichung geprüft. Sprachdateien, Platzhalter und verwendete Schlüssel in Deutsch, Englisch und Türkisch sowie der generierte englische Ersatztext wurden abgeglichen.
- Die lokal ausführbaren Prüfungen aus den CI-Abläufen umfassen HACS-Schema und Katalog, Hassfest mit null ungültigen Integrationen, Ruff F/E9, Syntax, JSON, vorbereitete Geodaten und Tests. 177 Python-Dateien ließen sich kompilieren. Die Abhängigkeitsprüfung meldete in allen vier Umgebungen kompatible Pakete. Es wurde kein entfernter GitHub-Actions-Lauf ausgelöst.

### Update und Neustart in tatsächlich gestartetem HA 2026.12.2

Die Proben liefen in temporären HA-Konfigurationen. Für jeden Wechsel wurden die Komponentendateien zwischen getrennten Prozessen ausgetauscht. Zwei Räume, Raumzuordnungen, Optionen, IDs und Aktivierungszustände wurden kontrolliert. Der vorbereitete Datenbestand wurde beim Upgrade lokal eingelesen. Beim Neustart waren keine weiteren Kopien nötig.

| Ausgangslage des Zweiraumtests | Befund nach Update und Neustart |
| --- | --- |
| v0.12.2 | Alle 18 Registry-Einträge blieben unverändert. Hinzu kamen genau zwei standardmäßig deaktivierte Empfehlungs-Binärsensoren. |
| Früher Alpha-Stand mit vollständiger Registry | 20 vor und 20 nach dem Wechsel. Der ursprüngliche Test auf vollständige Gleichheit bestand. |
| Frische Einrichtung mit PREPUSH, GEO, CAPFIX, LOCALGEO oder RECHECK | Die Ausgangsstände registrierten im Test nur 18 Einträge. Alle 18 blieben erhalten. Genau die beiden bisher fehlenden optionalen Lüftungsstatussensoren kamen deaktiviert hinzu. |
| v0.12.2 mit ausdrücklich aktivierten Lüftungsstatussensoren | Identische Entity-IDs und aktivierte Einträge. In beiden Räumen jeweils `closed → airing → closed` vor dem Update, nach dem Update und nach vollständigem Neustart. |

**Erklärung zur Abweichung im alten Vergleichswerkzeug.** Bei CAPFIX, LOCALGEO und RECHECK scheiterte `tools/check_region_upgrade.py` mit der Forderung, dass auch die Zahl der Einträge gleich bleibt. Die Einzelprüfung fand in jedem Fall ausschließlich die beiden zuvor fehlenden `_airing_status`-Einträge. Das alte Werkzeug ist unverändert. Der zusätzliche Test `tools/check_status_upgrade.py` prüft für den betroffenen Ausgangsstand die exakten Ergänzungen, ihre Raumzuordnung und den deaktivierten Standard. Er vergleicht bei allen vorhandenen Einträgen auch die internen Registry-IDs, Entitäts-IDs, Unique-IDs und den Aktivierungszustand. Beim nächsten Start muss der vollständige Bestand identisch sein. Der zusätzliche Test bestand für v0.12.2 und die fünf genannten Alpha-Stände. Es wird keine bestehende Entität gelöscht oder zurückgesetzt.

Die Einrichtungsprüfungen auf HA 2026.6.0 und 2026.12.2 deckten zudem Migration 1.15 auf 1.16, gemischte Kontakte, fehlende Werte, Aktivierung, Deaktivierung und acht Neuladungen ab. HA 2026.12.2 diente diesen Betriebs- und Upgrade-Proben. Die vollständige pytest-Matrix lief auf den drei oben genannten Testversionen.

## Geodaten und Grenzen

Die Länderkarte mit 254 Datensätzen, die DWD-Datenbank mit 402 Kreiswarngebieten und die Topologieinformationen bleiben gegenüber RECHECK bytegleich. Die Datenbankintegrität wird im fertigen Archiv geprüft. Die 48 Plätze im Geometriecache bleiben erhalten. Die geprüfte MeteoAlarm-Ausgabe vom 13.11.2026 mit 2.019 Regionen und 1.811 Zuordnungen wurde einmal im Testnetz vom konfigurierten Anbieter geladen, verifiziert und lokal aufgebaut. Die Messung dauerte 12,19 Sekunden. Es gab eine erfolgreiche örtliche Abfrage im frisch aufgebauten Bestand. Weder diese Datenbank noch deren Rohdateien oder alte Geodaten-GZIPs sind im Archiv enthalten.

Der GEOS-Abgleich mit 419 archivierten Polygonen, darunter 417 gültige und zwei ungültige, und 12.000 synthetischen Fällen ergab dasselbe Ergebnis wie der bestehende Vergleichslauf. Die künftige Editionsumschaltung wurde mit Testdaten geprüft. Bei Abbruch bleibt die geprüfte Ausgabe erhalten. Die Aufbewahrung der letzten Feedtexte und geprüften Details für den lokalen Abgleich erfolgt im Arbeitsspeicher. Es gibt keinen neuen periodischen Abruf.

Die Nutzungsrechte für externe Geodaten bleiben eine getrennte Frage. Der technische Versuch enthält keine Freigabe zur Weiterverteilung. Der Lizenzvermerk und die Quellendokumentation im Projekt bleiben bestehen. Die dokumentierten HA-Prüfungen liefen in isolierten Testinstanzen, ohne Zugriff auf eine produktive Wohnung, ein produktives Wohnmobil oder Nutzerautomationen. Warnungsfehler, Fahrt, Abrufverzögerungen und künftige Dateneditionen wurden kontrolliert simuliert.

## Laufzeit und Arbeitsspeicher

Median unterschiedlich angeordneter Läufe in frischen Linux-Prozessen mit HA 2026.9.0. Drei Läufe je Stand für das Anlegen des Zweiraumeintrags, fünf für die übrigen Vergleiche. CPU-Zeit und verstrichene Zeit stehen jeweils in Millisekunden. Der Spitzenwert umfasst den gesamten Prozess.

| Messung | RECHECK CPU / Zeit | Neu CPU / Zeit | RECHECK / Neu Spitzen-RAM in MiB |
| --- | ---: | ---: | ---: |
| Zweiraumeintrag anlegen | 38,99 / 38,38 | 41,14 / 40,97 | 214,81 / 214,93 |
| 192 unterschiedliche Gebietsabfragen mit leerem LRU | 175,05 / 175,06 | 184,26 / 184,28 | 133,34 / 133,59 |
| 960 Treffer im gefüllten LRU | 15,14 / 15,14 | 14,94 / 14,94 | derselbe Prozess wie oben |
| 417 CAP-Polygone mit Treffern | 128,65 / 129,53 | 122,36 / 122,38 | 145,95 / 145,95 |
| 417 CAP-Polygone ohne Treffer | 98,91 / 99,04 | 100,60 / 100,65 | derselbe Prozess wie oben |

Die Einrichtung und die kalte Gebietsabfrage dauerten in diesem Labor etwas länger. Die warme Abfrage lag sehr nahe am Ausgangsstand. Bei den CAP-Stichproben hängt die Richtung vom Trefferfall ab. Die Messungen belegen keine allgemeine Beschleunigung und geben keine feste Laufzeit auf dem Raspberry Pi oder Home Assistant Green vor.

## Geänderte Dateien

21 vorhandene Dateien wurden bearbeitet und vier Dateien hinzugefügt. Die folgenden 17 Integrationsdateien liegen unter `custom_components/lueftungsberater/`.

| Bereich | Dateien |
| --- | --- |
| Fenster und CO₂ | `airing.py`, `co2_hysteresis.py`, `coordinator.py` |
| Standort | `outside.py` |
| Warnung, Speicher und Editionswechsel | `auto_polling.py`, `auto_providers.py`, `national_warnings.py`, `region_store.py`, `safety_state.py` |
| Sensoren, Wetter und Remote-Daten | `sensor.py`, `providers.py`, `api.py` |
| Karten und Sprachen | `frontend/lueftungsberater-card.js`, `frontend/english.js`, `translations/de.json`, `translations/en.json`, `translations/tr.json` |

Weitere Pfade ab Projektwurzel

- Dokumentation in `CHANGELOG.md`, `docs/ENTWICKLUNGSBERICHT-v0.12.3.md`, `docs/GEODATEN.md` und `docs/RELEASE-NOTES-v0.12.3.md`.
- Neue Tests in `tests/test_v0123_observed.py`, `tests/test_v0123_cap_recovery.py` und `tests/browser/v0123_recheck.cjs`.
- Neue ergänzende Registry-Prüfung in `tools/check_status_upgrade.py`.

Die bisherigen Tests, das Manifest, die mitgelieferten Datenbestände und unter anderem `binary_sensor.py`, `engine.py` und `polling.py` sind bytegleich mit RECHECK. Die exakten Identitäten aufgehobener Warnungen werden in der automatischen Warnungsverarbeitung weitergegeben. Der HTTP-Taktgeber bleibt unverändert.

## Reproduzierbarkeit

Die vollständige historische Prüfung setzt die private CAPFIX-Vergleichsablage und die geprüfte temporäre Regionsdatenbank voraus. Die Vorbereitung steht in `docs/GEODATEN.md`. In der jeweiligen HA-Testumgebung wurden die Projektprüfungen einschließlich der neuen Fälle wie folgt ausgeführt.

```sh
python -m pytest -q -p no:cacheprovider tests/test_*.py tests/capfix_history.py
python tools/validate_translations.py
python tools/build_card_fallback.py --check
ruff check custom_components/lueftungsberater tests --select F,E9
node tests/browser/v0123_recheck.cjs
```

Die Browserprüfung benötigt Playwright mit Chromium. Die beiden unabhängigen Abnahmepakete liefen getrennt vom Projekt. Der Prüfstand enthält keine privaten Testarchive im HACS-Paket. Als technische Grundlagen dienten die [Home-Assistant-Dokumentation für Sensoren](https://developers.home-assistant.io/docs/core/entity/sensor/), [OASIS CAP 1.2](https://docs.oasis-open.org/emergency/cap/v1.2/CAP-v1.2-os.html) und [RFC 4287 zu Atom](https://www.rfc-editor.org/rfc/rfc4287). Die zusätzlichen konservativen Entscheidungen für widersprüchliche Daten sind Anforderungen dieses Projekts.
