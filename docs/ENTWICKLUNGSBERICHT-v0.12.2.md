# Entwicklungsbericht · Lüftungsassistent v0.12.2

Stand 30. November 2026. Ziel ist das reguläre Update bestehender Home-Assistant-Installationen über den Community-Katalog. Das ZIP enthält das vollständige Repository einschließlich der GitHub-Workflows, Tests, Dokumentation und Integrationsdateien.

## Ausgangspunkt und Update

Die 197 Dateien des bereitgestellten v0.12.1-COMPLETE-Archivs stimmen bytegenau mit den gleichnamigen Dateien des veröffentlichten Tags `v0.12.1` überein. Der Git-Tag enthält zusätzlich zwei aus früheren Versionen stammende Gzip-Geosammlungen. Das COMPLETE-Paket lässt diese wie die übergebene Vorlage weg. Die ausgelieferte, unveränderte SQLite-Datei enthält die bereits indexierten Geometrien. Die Laufzeit greift weiterhin über den vorhandenen Executor und begrenzten Cache auf sie zu. Ein Repository-Update aus entpackten Dateien muss die beiden alten Dateien nicht löschen, damit die Integration funktioniert. [Git-Basis 154f8cd](https://github.com/svemmiii/lueftungsberater/tree/154f8cdb782f49747cd686ee7e4bdfa002dd7683) · [Herkunft der Geodaten](https://github.com/svemmiii/lueftungsberater/blob/154f8cdb782f49747cd686ee7e4bdfa002dd7683/custom_components/lueftungsberater/assets/SOURCES.md)

Manifest, Integrationskonstante und Modulversion der Kartenressource stehen auf 0.12.2. Der Konfigurationsstand bleibt 1.16. Bereits eingerichtete Installationen werden aktualisiert und neu gestartet. Raum- und Entitätsidentitäten, Remote-Freigaben, Fensterkontakte, Schwellenwerte, gespeicherte Sitzungen und Browser-Schlüssel verwenden ihre bisherigen Formate. Es gibt keine zusätzliche Migration. Bewertungs- und Sperrkriterien, Mindestlüftungszeit und Abbruchregeln sind unverändert.

## Außenluft, Modelllauf und tatsächliche Quelle

| Situation | Verhalten in v0.12.2 |
| --- | --- |
| Eigener Außen-CO₂-Fühler liefert einen plausiblen, frischen Wert | Wert und Herkunft stammen vom eigenen Sensor. Der bestehende Gültigkeitsrahmen beträgt 30 Minuten. |
| Eigener Fühler ungültig oder ausgefallen | Bei automatischem Wetter kann ein gültiger CAMS-Wert übernehmen. Kehrt der Fühler zurück, haben sein Messwert und sein Verlauf wieder Vorrang. |
| Ein CAMS-Feld fehlt bei erfolgreichem HTTP-Abruf | CO₂, PM₂.₅, PM₁₀, NO₂ und O₃ erhalten je einen Antwortstatus. Vorhandene gültige Nachbarfelder bleiben nutzbar. Methan gehört weiterhin nicht zu den Eingangsgrößen der Integration. |
| Vorheriger Wert noch verwendbar | Die Integration bewahrt seinen ursprünglichen Modell-/Messzeitpunkt und erfolgreichen Abruf. Für automatische Luftwerte gilt weiterhin eine Altersgrenze von unter drei Stunden. Ein neuer HTTP-Erfolg für PM₁₀ verlängert die CO₂-Gültigkeit nicht. |
| Fehlerhafte Antwort | Fehlender Inhalt, unplausible Zahl, fehlender oder zukünftiger Zeitstempel, alter Wert und Transportfehler werden unterschieden. Für Modell-CO₂ gelten weiterhin 250 bis 2.000 ppm. Die bestehende lokale Plausibilitätsprüfung bleibt erhalten. |
| Geeignete UBA-Station fehlt für einen Schadstoff | Die bestehende Entfernungsreihenfolge berücksichtigt weitere geeignete Kandidaten. Gültige Stationsmessungen haben für diese Schadstoffe Vorrang. Läuft eine Messung zwischen zwei Abrufen ab, kann der noch gültige Modellwert sofort übernehmen. |
| Teilweiser oder vollständiger Ausfall | Bei einem Teilausfall erfolgt nach rund einer Minute ein gemeinsamer Zusatzversuch nur für die betroffenen Variablen. Erst vollständige Erholung gibt einen neuen solchen Versuch frei. Die regulären Abrufe laufen weiter. Beim vollständigen Ausfall greift der vorhandene begrenzte Fehlerpfad. |
| Modelllauf verspätet | Ein Abruf der globalen GHG-Metadaten erfolgt im Hintergrund, sobald der automatische Luftdatenpfad sie braucht. Alle Einträge teilen denselben Abruf und die sechsstündige Abfragegrenze, auch bei HTTP-Fehlern. Ab zwei ausgebliebenen nominalen Laufintervallen seit Initialisierung zeigt die Diagnose `delayed`. Der Schwellenwert ist eine Heuristik. |
| Vorhersageende erreicht | Ein vor dem bekannten Ende datierter CO₂-Punkt wird über diese Grenze hinaus nicht weiterverwendet. Ein neuer, plausibler Punkt aus der Daten-API kann bereits zum Folgelauf gehören, während die Metadaten noch den alten Lauf nennen. Die anderen CAMS-Produkte haben eigene Datengrundlagen. |
| Neustart oder Ortswechsel | Die Installation baut den standortbezogenen Evidenzzustand neu auf. Ein ausstehender Abruf des alten Standorts darf den neuen Eintrag nicht überschreiben. Bei einem Neustart ohne gültige Daten bleibt CO₂ ohne Wert. |

Die Raumkarte kennzeichnet den Wert als CAMS-Modell oder eigenen Sensor. Die Historie verwendet bei einem gültigen eigenen Fühler dessen Recorder-Entität. Modellwerte können über den vorhandenen, separat aktivierbaren Historien-Hilfssensor aufgezeichnet werden. Historische Messpunkte erhalten durch dieses Update keine nachträglich angenommene Quelle.

### Diagnose und Ressourcen

Der Diagnoseexport liest RAM und aktuelle HA-Zustände. `outdoor_air.metrics` zeigt je Luftgröße bevorzugte und tatsächliche Quelle, Status, Alter, die letzte erfolgreiche Evidenz sowie den geplanten Modellabruf oder gezielten Wiederholungsversuch, soweit vorhanden. `model_response` und `validity` können voneinander abweichen, etwa bei einer inzwischen fehlenden Providerantwort und einem noch gültigen Cachewert. Bei bereits abgelaufenem Wert bleiben der letzte bekannte Modellzeitpunkt und das Alter zur Fehlersuche sichtbar. Für manuelle Sensoren ist der HA-Meldezeitpunkt die verfügbare Zeitbasis. Eine fehlende Zeitangabe erscheint als `null`.

`automatic_weather` dokumentiert die Herkunft der automatischen Wetterfelder vor manuellen Überschreibungen. Die DWD- bzw. UBA-Normalisierung der Vorversion verwirft bereits ungeeignete Stationsmessungen. Für verworfene Stationsrohwerte ist daher keine vollständige nachträgliche Fehlerklassifikation möglich. `cams_greenhouse_gas_run` trennt Initialisierung, Bereitstellung beim Anbieter, Ende des Datenhorizonts und den lokalen letzten erfolgreichen Metadatenabruf. Die von mehreren Einträgen geteilten Metadatenaufrufe werden dort separat gezählt. [Dokumentation des Modellstatus](https://open-meteo.com/en/docs/model-updates) · [Metadaten-Endpunkt](https://air-quality-api.open-meteo.com/data/cams_global_greenhouse_gases/static/meta.json)

Der Export enthält Quellenklassen und UTC-Zeitpunkte. Eigene Entitätsnamen, Koordinaten, Stationsnamen, Zugangsdaten und freie Provider-Fehlermeldungen werden nicht als Messgrößendiagnose ausgegeben. Neue Diagnosefelder werden nicht auf Sensorattribute geschrieben. Ein Recorder-Test änderte 25-mal HTTP-Zähler und Messgrößendiagnosen bei identischer Empfehlung. Die Recorder-Datenbank enthielt anschließend eine Zustandszeile.

Pro Standort bleibt die vorhandene Taktung für Luft und Wetter erhalten. Identische Koordinaten und Variablen teilen eine laufende Luftmodellabfrage oder ihre kurzzeitig gespeicherte Antwort. Der gemeinsame Cache fasst höchstens 32 Abfrageschlüssel. Vollständige Antworten bleiben bis zu fünf Minuten wiederverwendbar, lückenhafte Antworten und Transportfehler höchstens 30 Sekunden. Die Messwertgültigkeit wird unabhängig davon geprüft. Ein HA-weiter, zeitlich begrenzter Hintergrundabruf ohne Standortparameter lädt die Metadaten. Weder ein langsamer Metadatendienst noch sein Ausfall ist Voraussetzung für eine Raumempfehlung.

## Prüfung unabhängiger CO₂-Quellen

Die Stichproben stammen vom 30. November 2026 gegen 16:09 UTC. Berlin wurde als öffentlicher Teststandort verwendet. Die Ergebnisse bewerten die Nutzbarkeit für einen aktuellen Fensterhinweis. Sie beschreiben den jeweiligen veröffentlichten Datenstand, nicht die generelle Funktionsfähigkeit der Messgeräte.

| Quelle | Reale Evidenz, Abdeckung und Qualität | Zugang, Grenzen und Entscheidung |
| --- | --- | --- |
| Open-Meteo / CAMS GHG | Weltweites Modellprodukt. Berlin lieferte für 16:00 UTC **500 ppm**. Der Metadatensatz meldete Initialisierung **29.11. 00:00 UTC**, Verfügbarkeit **30.11. 14:52:55 UTC**, Datenende **04.12. 03:00 UTC**, Gitter-Zeitschritt 10.800 s, nominale Aktualisierung 86.400 s. | Primärmodell. Kostenfreier öffentlicher API-Zugang für nichtkommerzielle Nutzung, mit Namensnennung. Genannte Obergrenzen unter 10.000 Abrufen/Tag, 5.000/Stunde und 600/Minute. Laut Anbieter zählen Metadaten nicht gegen Tages-/Monatsbudgets. Andere Koordinaten oder ein zweiter Zugang zum selben CAMS-Produkt sind kein unabhängiger Ersatz. [Luftdaten](https://open-meteo.com/en/docs/air-quality-api) · [Bedingungen](https://open-meteo.com/en/terms) |
| ICOS Atmosphere NRT (Europa) | Echte, stündlich gemittelte CO₂-Messungen mit automatischer Level-1-Qualitätskontrolle. Die jeweils neueste veröffentlichte Version für **Schauinsland, 12 m**, und **Steinkimmen, 32 m**, endete laut maschinenlesbaren Metadaten jeweils am **29.11. um 23:00 UTC**. Die Reihe war beim Prüfen bereits gut 17 Stunden hinter der aktuellen Zeit. Am Schauinsland liegt die Station zusätzlich auf rund 1.205 m über Meereshöhe. | ICOS erzeugt NRT-Reihen innerhalb von 24 Stunden. Level 2 folgt laut Produktbeschreibung mit 6–12 Monaten Abstand. CC BY 4.0 und Quellenangabe. Für die getestete Metadatenabfrage war kein Schlüssel erforderlich. Eine garantierte Stundenverfügbarkeit oder numerische Abrufquote ließ sich nicht belegen. Als automatischer Ersatz für aktuelle Außenluft an einem beliebigen Fenster ungeeignet. [Produkt](https://www.icos-cp.eu/data-products/ATM_NRT_CO2_CH4) · [Schauinsland](https://meta.icos-cp.eu/objects/4PfhEwxivlI40N1jwa0mqFm2) · [Steinkimmen](https://meta.icos-cp.eu/objects/sE3vTJGM0-08AjeiDjGAlARQ) · [Lizenz](https://www.icos-cp.eu/data-services/data-portal/data-licence) |
| SmartSMEAR (Finnland) | Öffentliche Stationskanäle **Hyytiälä 4,2 m**, **Värriö 0,6 m** und **Kumpula** wurden für 29.11. 00:00 bis 30.11. 18:00 Stations-Standardzeit (UTC+2) abgefragt. In den 42 Stundenzeilen je Kanal enthielten sowohl `CHECKED` als auch `ANY` jeweils **null numerische Werte**. Geprüfte Variablen: `HYY_GAS.CO242`, `VAR_GAS.CO206`, `KUM_EDDY.av_c`. | Öffentlicher Lesezugang ohne Schlüssel, CC BY 4.0 laut Dienst. Eine feste Abfragequote und zeitgenaue Liefergarantie ließen sich nicht belegen. Räumlich begrenzt, im geprüften Zeitraum auch vor Ort kein belastbarer Fallback. [SmartSMEAR](https://smear.avaa.csc.fi/) · [Dienstbeschreibung](https://research.csc.fi/eosc-services/smartsmear-ekosysteemin-ja-ilmakehan-vuorovaikutusten-mittausasemien-tietopalvelu/) · [Variablenkatalog der API](https://smear-backend-avaa-smear-prod.2.rahtiapp.fi/structure) |
| NOAA GML | Kontinuierliche Messungen an ausgewählten Hintergrundobservatorien. Der geprüfte stündliche Mauna-Loa-Archivdatensatz nennt als letzte Aktualisierung **11.08.2026**, als letztes abgedecktes Datum **31.12.2025**. | Öffentliches Archiv; NOAA nennt CC0 und bittet um Quellenangabe. Ein Hintergrundobservatorium auf Hawaii bildet die lokale Außenluft einer Wohnung in Europa nicht ab. Für die ausgewertete Datei ist eine Abrufquote für eine Live-API gegenstandslos. [Datensatz](https://gml.noaa.gov/data/dataset.php?item=mlo-co2-observatory-hourly) · [Nutzungsangaben](https://gml.noaa.gov/data/dataset.php?item=co2-observatory) |
| Deutsches UBA-Luftmessnetz | Die für die bestehende Integration verwendete Komponentenliste lieferte zwölf Einträge. CO steht für Kohlenmonoxid. CO₂ fehlt in diesem Luftdaten-Endpunkt. Messstellen und Reservekandidaten bleiben für tatsächlich gemeldete Schadstoffe nutzbar. | Öffentlich abrufbar. Die CO₂-Prüfung endet beim fehlenden Messkanal. Dieselbe Behörde kann über andere Forschungssysteme CO₂ publizieren, wie das ICOS-Beispiel zeigt. [Komponentenliste](https://luftdaten.umweltbundesamt.de/api-proxy/components/json?lang=en) · [UBA-Schnittstellenbeschreibung](https://www.umweltbundesamt.de/system/files/medien/358/dokumente/schnittstellenbeschreibung_luftdaten_api_v4.pdf) |

**Entscheidung für v0.12.2.** Für einen automatisch gewählten externen CO₂-Ersatz fehlte bei den geprüften unabhängigen Kandidaten die Kombination aus nachgewiesener Aktualität und lokaler Repräsentativität. Daher wurden keine neuen Stationsabfragen aktiviert. In Regionen mit einem verlässlichen, separat als HA-Sensor eingebundenen Außenfühler kann dieser unmittelbar genutzt werden. Ohne aktuelle Evidenz bleibt der Wert unbekannt. Der Anbieter bestätigte im gemeldeten Vorfall das Nachverarbeiten fehlender Läufe und eine Änderung für frühzeitig abbrechende Läufe. [Open-Meteo #2372](https://github.com/open-meteo/open-meteo/issues/2372#issuecomment-7283107811) · [Anbieterkorrektur](https://github.com/open-meteo/open-meteo/commit/f1f0528cae60a0d72eeebdfa5195fc059e5e1a9a)

## Konfigurationsdialog, Sprachen und Karten

- Der lokale Dialog ermittelt die aktuell gültigen Warnquellen vor dem Anzeigen und erneut beim Speichern. Im Automatikmodus kann ein verwaister Verweis beim Speichern entfallen. Bei manueller oder kombinierter Auswahl erscheint ein lokalisierter Hinweis. Eine neu angelegte Integration gleichen Namens wird erst nach Auswahl übernommen. Ein vorhandener, gerade entladener Config Entry behält seine Zuordnung.
- Einträge zeigen ihren lesbaren Titel und bei Bedarf die Integration. Gleichnamige Einträge werden stabil unterschieden. Registrierte, vorübergehend zustandslose VOC- und NO₂-Sensoren bleiben bei einer Rekonfiguration auswählbar. Die übrigen Wetter-, Standort-, Temperatur-, Kontakt- und Notify-Zuordnungen nutzen die vorhandenen nativen HA-Selektoren. Nicht übermittelte optionale Abschnitte und zusätzliche gespeicherte Optionen bleiben beim Umbenennen erhalten.
- Einrichtung und Benachrichtigungen verwenden eine gemeinsame fehlertolerante Auflösung der Profilsprache. Home Assistant lädt das optionale Frontend-Modul über seinen asynchronen Importhelfer. Bei fehlendem Modul, fehlendem Helfer oder Lesefehler greift die Systemsprache. Fehlt ihr Sprachpaket, verwendet die Integration Englisch. Reguläre Texte liegen in den drei Übersetzungsdateien. Der englische Karten-Fallback wird daraus erzeugt.
- Im Chromium-Test war bereits in v0.12.1 ein verlorener Klick auf „Einzelwerte“ nach dem Inaktivitätstimer reproduzierbar. War die Zeitraumwahl noch fokussiert, löste der Timer eine aufgeschobene Neuzeichnung aus, die beim Fokuswechsel den angeklickten Button ersetzte. Jetzt aktualisiert der Timer den vorhandenen Live-Ausschnitt direkt. Ohne fokussierte Zeitraumwahl bleibt die normale Neuzeichnung erhalten.
- Beide READMEs verlinken denselben Katalogeintrag, unterscheiden Marketplace ab 2026.11 von HACS in 2026.6–10 und zeigen dieselben drei englischen Originalaufnahmen. Die PNGs liegen ausschließlich unter `docs/images/`. Ihre Bilddaten wurden mit den Uploads verglichen. [Marketplace](https://www.home-assistant.io/integrations/marketplace/) · [My-Link-Spezifikation](https://hacs.dev/docs/use/my/) · [Community-Katalog](https://github.com/hacs/default/blob/master/integration)

## Qualitätsprüfungen

| Prüfung | Ergebnis |
| --- | --- |
| Vollständiges Pytest auf HA 2026.6.0 (Mindestversion) | **10.495 bestanden** in 139,01 s mit pytest-homeassistant-custom-component 0.13.336 |
| Vollständiges Pytest auf HA 2026.9.0 (fester CI-Stack) | **10.495 bestanden** in 143,26 s mit pytest-homeassistant-custom-component 0.13.363 |
| Vollständiges Pytest auf HA 2026.10.4 (aktuell passender Pytest-Stack) | **10.495 bestanden** in 142,68 s mit pytest-homeassistant-custom-component 0.13.375 |
| Basisvergleich | Der unveränderte Git-Tag v0.12.1 bestand im festen Stack mit 10.466 Tests. Die neue Suite ergänzt 29 Python-Testfälle, einschließlich der parametrisierten Fälle. |
| Nativer HA-Core 2026.6.0 und 2026.11.0 | Echte temporäre HA-Instanz, HTTP über Loopback, Menü und lokaler Dialog, Config Entry von 1.15 auf 1.16, Laden, Übersetzungen, Warnhinweis bei gelöschter Quelle, Entladen und Umbenennen mit explizitem Wechsel zur Automatik erfolgreich. Die isolierte Umgebung liefert eine leere Adapterliste. |
| Frontend | Node-Syntaxprüfungen bestanden. Alle 28 vorhandenen und neuen Frontend-Testdateien bestanden; die Quellenanzeige ist in Deutsch, Englisch und Türkisch geprüft. |
| Chromium 158.0.8127.0 | 6 h, 24 h, 7 und 30 Tage, Hover/Klick/Touch, gespeicherte Klappzustände, Fünf-Minuten-Rückkehr bei fokussiertem Auswahlfeld, unabhängige Karten, Profilwechsel, Escaping und 15 Theme-/Deckkraftkombinationen bestanden. Beim Burst aus 500 Pointer-Ereignissen ein Readout-Render und keine neue Historienabfrage. |
| Dokumentation | Drei Originalbilder bytegenau geprüft. Beide README-Bildausschnitte mit Chromium geprüft: bei 320 px untereinander, bei 768 px Hauptkarte und Historie nebeneinander, jeweils ohne Überlauf. Lokale Verweise der überarbeiteten Dokumentation sind auflösbar. |
| Sprachen und statische Prüfungen | Vollständigkeit, Platzhalter, benutzte Schlüssel, generiertes englisches Fallback, JavaScript-Syntax und Ruff F/E9 bestanden. |
| Offizielles Hassfest | Stand Home Assistant Core 2026.11.0, Commit `74cf5a49`, offizieller CLI-Lauf mit allen für externe Integrationen aktiven Validatoren: eine Integration geprüft, null ungültig. Der lokale Linux-Lauf verwendet den Multiprocessing-Startmodus `fork`, da dieser Host den Unix-Socket des Standard-Forkservers nicht zulässt. Die Prüfliste ist unverändert. |
| Marketplace und HACS | Der native Marketplace-Manifestparser aus HA 2026.11.0 akzeptiert Name und Mindestversion. Die reguläre Katalogliste in `hacs/default` enthält das Repository. Der veröffentlichte Basiscommit hat einen erfolgreichen offiziellen HACS-Lauf. Die HACS-GitHub-Action prüft ein GitHub-Repository mit Actions-Kontext und Token. **Für den noch unveröffentlichten v0.12.2-Stand liegt kein gehosteter Action-Lauf vor.** Beide Workflow-Dateien sind gegenüber dem veröffentlichten v0.12.1 bytegleich. Push, Pull Request, Zeitplan, manueller Start und die separate Testmatrix bleiben erhalten. [HACS-Action](https://github.com/hacs/action) · [Grüner HACS-Lauf der Basis](https://github.com/svemmiii/lueftungsberater/actions/runs/46364930033/job/141668324736) |

**Einordnung von HA 2026.11.** Die am Prüftag aktuelle veröffentlichte Version 0.13.375 des externen Pytest-Helfers bindet HA 2026.10.4. Eine zusätzliche Vollsuite mit einem erzwungenen HA-2026.11.0-Override startete wegen inkompatibler Testhelferimporte nicht. Auch bei korrekter Initialisierung von `httpx2` erwartet der Helfer einen im neuen HA-Core entfernten Logger-Helfer. Für November wird deshalb nur der tatsächlich durchlaufene native Systemtest ausgewiesen. [Paket-Metadaten](https://pypi.org/pypi/pytest-homeassistant-custom-component/0.13.375/json)

**Zwischenbefund.** Bei parallelen Matrixläufen trat im vorhandenen Prognose-Retry-Test eine Zeitabhängigkeit auf. Die Prüfung las den Zustand nach dem allgemeinen HA-Wartesignal, das Config-Entry-Hintergrundaufgaben ausdrücklich ausnimmt. Der Test wartet jetzt auf die echte Veröffentlichung des frischen Werts am Coordinator. Er prüft weiter exakt zwei Wetterabrufe, einen unabhängigen Metadatenabruf sowie die Aufhebung des Timers beim Entladen. Der Browsertest zum Historienklick lief mit derselben Prüfung gegen die Basis und gegen die Korrektur. Keine Tests oder Workflow-Jobs wurden deaktiviert.

Die Ausfallsimulationen umfassen HTTP-Gesamtausfall, Neustart, lange Teillücke, Normalisierung von NaN und außerhalb der Plausibilität liegenden Zahlen, fehlende und ungültige Zeitpunkte, verzögerten Lauf mit gültigem Stundenwert, abgelaufenen Horizont, Modell-/Stationswechsel und Rückkehr des eigenen Fühlers. Der Retry-Scheduler wurde zusätzlich über drei simulierte Tage vollständigen Ausfalls mit begrenzten frühen Wiederholungen geprüft. Die übrige Suite prüft unter anderem Raumampel, fünfminütige Mindestlüftung, Abbruch, Hardlocks, allgemeine Warnungen und Remote-Snapshots.

## Vorher und nachher

Der mitgelieferte Benchmark `tools/benchmark_air.py` verwendet dieselben dekodierten HTTP-Antworten, echte Provider-Normalisierung und den regulären Polling-Job beider Versionsstände. Pro Szenario und Version liefen drei separate Python-Prozesse mit je 288 Viertelstundenzyklen (72 simulierte Stunden). Die Modelle liefen mit identischen, öffentlichen Testkoordinaten. Waren zwei Installationen aktiv, wurden sie im selben Zyklus bedient. Die Untersuchung zählt logische HTTP-Aufrufe an der Transportgrenze, einschließlich gezielter Nachfragen und globaler Metadaten. Es wurde kein Lasttest gegen externe Dienste ausgeführt.

| Stand | Installationen | CO₂ | Regulär / gezielt / Meta | Prozess-CPU gesamt | Spitzen-RSS | Event-Loop p95 | Zyklus p95 |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| v0.12.1 | 1 | vorhanden | 288 / 0 / 0 | 38,09 ms | 118,29 MiB | 0,059 ms | 0,214 ms |
| v0.12.2 | 1 | vorhanden | 288 / 0 / 12 | 45,13 ms | 118,57 MiB | 0,070 ms | 0,264 ms |
| v0.12.1 | 1 | fehlt | 288 / 0 / 0 | 38,84 ms | 118,34 MiB | 0,061 ms | 0,200 ms |
| v0.12.2 | 1 | fehlt | 288 / 1 / 12 | 47,62 ms | 118,33 MiB | 0,067 ms | 0,252 ms |
| v0.12.1 | 2 | fehlt | 576 / 0 / 0 | 79,31 ms | 118,36 MiB | 0,056 ms | 0,357 ms |
| v0.12.2 | 2 | fehlt | 288 / 1 / 12 | 63,87 ms | 118,34 MiB | 0,055 ms | 0,323 ms |

Die Tabelle zeigt jeweils den Median der drei Läufe. „Event-Loop p95“ misst die Laufzeit bis zu einem vor dem Job eingereihten Callback. „Zyklus p95“ schließt die Verarbeitung aller Einträge und einen Scheduler-Umlauf ein. Der Spitzen-RSS umfasst Python und die importierten HA-Bibliotheken. Die CPU-Zeit einer einzelnen Installation steigt durch die getrennte Prüfung der Messgrößen. Zwei zeitgleich abrufende Installationen sparen dagegen einen vollständigen Modellabruf pro Zyklus. Auf realen Installationen hängt die Einsparung vom zeitlichen Abstand ihrer Abrufe ab. Die Messung deckt den Luftdatenpfad ab. Netzwerk-Latenz, HA-Gesamtlast und Speicherverbrauch auf einem Raspberry Pi wurden nicht gemessen.

Reproduktion mit denselben Python-Abhängigkeiten:

```sh
python tools/benchmark_air.py --project-root /pfad/zur/v0.12.1
python tools/benchmark_air.py --project-root /pfad/zur/v0.12.2
python tools/benchmark_air.py --project-root /pfad/zur/v0.12.2 --missing-co2 --entries 2
```

## Dateiübersicht

Die Liste vergleicht die Nutzdateien mit dem veröffentlichten Git-Tag. Gegenüber dem hochgeladenen COMPLETE-Archiv wurden keine Dateien entfernt.

### Geändert (24)

- `CHANGELOG.md`
- `PROVIDER_COVERAGE.md`
- `README.md`
- `custom_components/lueftungsberater/api.py`
- `custom_components/lueftungsberater/auto_polling.py`
- `custom_components/lueftungsberater/auto_providers.py`
- `custom_components/lueftungsberater/config_flow.py`
- `custom_components/lueftungsberater/const.py`
- `custom_components/lueftungsberater/diagnostics.py`
- `custom_components/lueftungsberater/frontend/english.js`
- `custom_components/lueftungsberater/frontend/lueftungsberater-card.js`
- `custom_components/lueftungsberater/language_packs.py`
- `custom_components/lueftungsberater/manifest.json`
- `custom_components/lueftungsberater/notifications.py`
- `custom_components/lueftungsberater/runtime.py`
- `custom_components/lueftungsberater/sensor.py`
- `custom_components/lueftungsberater/translations/de.json`
- `custom_components/lueftungsberater/translations/en.json`
- `custom_components/lueftungsberater/translations/tr.json`
- `docs/EINRICHTUNG.md`
- `docs/FEHLERBEHEBUNG.md`
- `tests/test_auto_weather_resilience.py`
- `tests/test_v0121_review.py`
- `tools/smoke_homeassistant.py`

### Hinzugefügt (10)

- `README.en.md`
- `custom_components/lueftungsberater/air_model.py`
- `docs/ENTWICKLUNGSBERICHT-v0.12.2.md`
- `docs/images/history.png`
- `docs/images/locations.png`
- `docs/images/room.png`
- `tests/frontend_v0122_sources_test.mjs`
- `tests/test_v0122_air.py`
- `tests/test_v0122_config.py`
- `tools/benchmark_air.py`

### Nur im alten Git-Tag vorhanden (2)

- `custom_components/lueftungsberater/assets/countries.json.gz`
- `custom_components/lueftungsberater/assets/meteoalarm_regions.json.gz`

Das ZIP hat die Repository-Dateien direkt an der Wurzel. Für eine manuelle Integration-Installation ist der Ordner `custom_components/lueftungsberater/` vorgesehen. Das Release wurde lokal vorbereitet. Ein GitHub-Push, Tag oder Upload eines GitHub-Releases erfolgte nicht.
