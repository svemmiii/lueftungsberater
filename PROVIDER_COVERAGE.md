# Automatische Wetter-, Luftqualitäts- und Warnquellen – v0.12.3 Alpha

## CAP-Zahlenfelder und Warnsprachen

Unterstützte CAP-Anbieterprofile erkennen strukturierte Böenangaben wie NWS `maxWindGust` und DWD `gusts` unabhängig vom Warntext. Die Einheit muss eindeutig und unterstützt sein; ebenso bleiben CAP-Gebiet, Warnzeitraum sowie eindeutig zugeordnete örtliche und zeitliche Einschränkungen verbindlich. Offene Grenzen wie `<90 [km/h]` dürfen nicht wie `90 km/h` behandelt werden. Unbekannte Parameternamen, fehlende Einheiten oder Warnfarben werden nicht zu erfundenen Böengeschwindigkeiten umgedeutet.

DE/EN/TR-Textmodule sind separat registriert und verwenden isolierte Parserzustände. Bisherige begrenzte FR/ES/IT/NL-Konstruktionen bleiben erhalten. `set_warning_language_enabled()` steuert Warntextmodule unabhängig von UI-Sprachen und strukturierten CAP-Feldern. Die Textgrammatik bleibt begrenzt; unbekannte Freitexte und unklare Entwarnungen liefern keine bestätigte Freigabe. Eine zuverlässig erkannte Schließanweisung bleibt bei abweichender Sprachkennzeichnung wirksam und trägt den Abweichungsvermerk in ihrer Provenienz.


Anbieterabdeckung überprüft anhand des übernommenen Provider-Codes aus v0.11.10 (Stand 25.10.2026); Integrationsversion 0.12.0. Hinweise zur Verteilung der HTTP-Abrufe und zu amtlichen Warnungen stehen in der README.

| Land / Gebiet | Wetter | Amtliche Warnquellen | Bevölkerungsschutz |
| --- | --- | --- | --- |
| Deutschland (DE) | nächste verfügbare DWD-POI-Messstation für Ist-Werte + separater koordinatenbasierter DWD-ICON-Forecast | NINA: MoWaS, KATWARN, BIWAPP, DWD, Hochwasser, Polizei | Ja, über die von NINA veröffentlichten Quellen |
| Österreich (AT) | Automatischer Wetteradapter | MeteoAlarm + AT-Alert | Ja, über AT-Alert |
| Belgien (BE) | Automatischer Wetteradapter | MeteoAlarm + BE-Alert | Ja, über den öffentlichen BE-Alert-CAP-Feed |
| Schweiz (CH) | Automatischer Wetteradapter | MeteoAlarm + Alertswiss | Ja, über Alertswiss |
| USA (US) | Automatischer Wetteradapter | NWS-Punktabfrage | Wetterwarnungen; kein vollständiger nationaler Zivilschutzadapter |
| Weitere unten genannte MeteoAlarm-Länder | Automatischer Wetteradapter | MeteoAlarm | Wetterwarnungen; kein zusätzlicher nationaler Zivilschutzadapter |
| Andere Länder / nicht auflösbarer Standort | Automatischer Wetteradapter, soweit erreichbar | Keine automatische Warnquelle | Nicht unterstützt; keine automatische Entwarnung |

Weitere MeteoAlarm-Länder: AD, BA, BG, HR, CY, CZ, DK, EE, FI, FR, GR, HU, IS, IE, IL, IT, LV, LT, LU, MT, MD, ME, NL, MK, NO, PL, PT, RO, RS, SK, SI, ES, SE, UA, GB. Die tatsächliche Verfügbarkeit hängt zusätzlich von den veröffentlichten Feeds und ihrer erfolgreichen Gebietsauflösung ab.

## Standort und GPS

Die Länderwahl folgt den Koordinaten, nicht der Zeitzone. Die mitgelieferten Natural-Earth-Länderpolygone sind kartographische Grenzen; Grenzlinien, Küsten und kleine Gebiete sind keine amtliche Katasterauflösung. Ein nicht eindeutig zuordenbarer Punkt wird als unbekannt behandelt.

Neben dem Home-Assistant-Heimpunkt kann eine `zone.*`-Entity als statischer wirksamer Standort gewählt werden. Für Zonen werden deren feste Latitude-/Longitude-Koordinaten verwendet; GPS-Frische- und Genauigkeitsregeln gelten ausschließlich für `device_tracker.*`. Unveränderte statische Zonen werden nicht allein wegen des Ablaufs von fünf Minuten neu initialisiert. Echte Standortänderungen und Standortausfälle trennen die bislang gültigen ortsabhängigen Providerdaten von den neuen Abrufen; bestätigte Sicherheitssperren bleiben quellengebunden. Die langfristige Luftqualitäts-Basislinie orientiert sich am akzeptierten Außenstandort und wird bei gewöhnlichen Aktualisierungen nicht zurückgesetzt.

Bei einem mobilen Tracker gelten Positionsmeldungen höchstens fünf Minuten als frisch. Vorhandene `gps_timestamp` oder `location_updated_at` werden bevorzugt; ansonsten dient Home Assistants `last_reported`, ersatzweise `last_updated`, als Meldungszeit. Ein weiter verfügbarer, aber nicht mehr meldender Tracker gilt somit nicht unbegrenzt als aktuell. Die letzte Position darf bis insgesamt 30 Minuten seit der letzten Positionsmeldung gehalten werden. Danach sind die automatischen Quellen nicht verfügbar. Es erfolgt kein stiller Wechsel auf den Heimstandort.

Wenn `gps_accuracy` vorhanden ist, muss es ein endlicher, nicht negativer Zahlenwert bis einschließlich 250 Metern sein. Schlechtere oder ungültige Angaben werden nicht als aktuelle neue Position akzeptiert. Die letzte ausreichend genaue Position kann weiterhin bis insgesamt 30 Minuten seit ihrer Meldung gehalten werden; wiederholte schlechte Meldungen setzen diese Uhr nicht zurück. Ohne vorherige gültige Position, insbesondere direkt nach einem Neustart, bleiben die automatischen Quellen unbekannt. Die 250-Meter-Grenze ist eine konservative Betriebsentscheidung dieser Integration, keine Vorgabe von Home Assistant. Fehlende optionale Genauigkeitsangaben werden aus Kompatibilitätsgründen weiterhin akzeptiert.

Ein Tracker, der alte Koordinaten ständig neu meldet und keinen tatsächlichen GPS-Zeitstempel liefert, lässt sich von einer gültigen wiederholten Positionsmeldung nicht unterscheiden. Für solche Geräte sollte der Tracker einen echten GPS-Zeitstempel bereitstellen.

## MeteoAlarm-Gebiete

CAP-Polygone und Kreise werden unabhängig voneinander geprüft. Eine fehlerhafte Teilfläche kann einen bestätigten Treffer weder im selben Gebiet noch in einem weiteren Gebiet verdecken. Bei der Höhenprüfung zählen nur nachgewiesene Treffer. Selbstkreuzungen, Rückläufe und Berührungen nicht benachbarter Kanten machen eine Kontur unzuverlässig. Unmittelbar aufeinanderfolgende identische Messpunkte sind zulässig.

Bei einer mehrdeutigen Auswahl zwischen Polygon und Gebietskennung bestätigt keine der beiden Alternativen den Standort. Eine davon unabhängige Fläche kann ihn weiterhin bestätigen. Bei gleichzeitiger Angabe von Polygon und Kennung berücksichtigt die Integration den ausdrücklichen MeteoAlarm-Parameter `use_polygon_over_geocode`. Ohne diese Angabe hat die explizite Fläche wie bisher Vorrang. Ein bestätigter Treffer in einem eigenständigen Gebiet bleibt wirksam. Wenn nur Ausschlüsse und ungeklärte Angaben vorliegen, bleibt die Quelle unsicher. Ein unbekanntes Gebiet allein kann keine neue Sicherheitssperre begründen und keine bestätigte Warnung aufheben.

Die Ländererkennung arbeitet unabhängig vom Warnanbieter. Erst bei tatsächlicher MeteoAlarm-Nutzung wird eine gemeinsame lokale Warngebietsdatenbank in `.storage/lueftungsberater_geodata/` bereitgestellt. Sie enthält 2.019 EMMA-Gebiete und 1.811 typisierte Aliase aus der gemeinsamen Veröffentlichung vom 13.11.2026. Zu EMMA_ID kommen NUTS2, NUTS3, FIPS, WARNCELL, WARNCELLID und CISORP. Nicht alle Länder liefern feste EMMA-Gebiete. So kamen bei der Prüfung der schwedischen und norwegischen Feeds die Flächen direkt als CAP-Polygone. Es gibt keine zusätzlichen periodischen Abrufe oder neuen Zugangsdaten.

Die [Liste der Länder](docs/geodata/countries.csv) dokumentiert die Stichprobe vom 15.12.2026. Die [Quellen und Bedingungen](custom_components/lueftungsberater/assets/SOURCES.md) und die [Geodatendokumentation](docs/GEODATEN.md) beschreiben den getrennten Bezug der Warngebiete und die Prüfung des lokalen Datenbestands. Das bisherige Verfahren für verlinkte CAP-Details bleibt erhalten.

## Nationale Dienste und Sicherheitsmodell

AT-Alert, Alertswiss und BE-Alert verwenden die öffentlich von ihren offiziellen Webseiten eingesetzten Endpunkte. Diese sind keine zugesichert stabilen, versionierten APIs. AT-Alert wird paginiert geladen. Bei Alertswiss wird zusätzlich das Alter des Feed-Heartbeats geprüft. Schemafehler und Ausfälle bleiben sichtbar; erfolgreich gelesene Warnungen anderer Quellen bleiben erhalten. Probe- und Übungsalarme werden ignoriert. BE-Alert wird über seinen aktuellen öffentlichen Feed mit `outdated=false` geladen. Der Feed muss seine Aktualität und den Active-Set-Filter bestätigen; passende Gebiete werden anschließend gegen die vollständigen CAP-Dokumente geprüft. Die amtliche Darstellung kennzeichnet manche Probetexte mit CAP-Status `Actual`, deshalb werden ausdrückliche Test-/Übungsangaben zusätzlich geprüft. Ein fehlendes CAP-Dokument kann keine Entwarnung bestätigen.

Warnungen werden zusammengeführt. Eine harte Lüftungssperre entsteht aus einer gültigen, relevanten Schließ-/Lüftungsanweisung oder aus eindeutig zugeordneten amtlichen Böenangaben ab 90 km/h mit 30 Minuten Vorlauf. Eine hohe Gefahrenstufe allein reicht nicht. Die numerische Böenregel gilt für unterstützte Anbieterprofile; unbekannte Einheiten, unklare Zeitangaben und nicht zuordenbare Höhenbereiche begründen für sich keine neue Windsperre. Textmodule für Deutsch, Englisch und Türkisch sowie eine begrenzte zusätzliche Erkennung weiterer Sprachen werten vorhandene Formulierungen aus. Mehrsprachige CAP-Blöcke können gemeinsam mit Herkunft, Gebiet und Zeitraum erhalten bleiben. Es gibt keine automatische Vollübersetzung und keine Garantie, dass jede beliebige freie Formulierung verstanden wird. Auch daraus folgt keine weltweite Abdeckung amtlicher Warnquellen.

Die Warnsensorattribute `warning_provider_coverage` und `warning_provider_error` machen Abdeckung und Fehler sichtbar. Verfügbarkeit und persistente Warnsperren behalten die jeweilige Quelle bei, damit die Entwarnung eines anderen Dienstes keine ausgefallene Quelle ersetzt.

## Installation und Migration

Vorhandene manuelle Wetter-Entities und Warnintegrationen bleiben über die bestehende Migration auf Minor-Version 14 erhalten. Die automatischen Wetterdaten werden intern genutzt; es wird weiterhin keine zusätzliche Home-Assistant-`weather.*`-Entity erzeugt. Die normalen Raumquellen und ihre Identitäten bleiben erhalten.

## Quellen

- DWD Synoptik-Stationskatalog: https://opendata.dwd.de/weather/weather_reports/stationlist_synoptic_germany.csv
- DWD POI-Messdaten (`*-BEOB.csv`): https://opendata.dwd.de/weather/weather_reports/poi/
- Open-Meteo DWD-ICON API (koordinatenbasierter Forecast aus DWD-ICON-Modellen): https://open-meteo.com/en/docs/dwd-api
- MeteoAlarm: https://meteoalarm.org/en/live/ und https://api.meteoalarm.org/metadata/v1/docs/openapi.yaml
- HA-MeteoAlarm-Dokumentation / Regionsübersicht: https://www.home-assistant.io/integrations/meteoalarm/
- Offizieller BE-Alert-Dienst: https://www.be-alert.be/fr und https://publicalerts.be/CapGateway/
- Offizieller AT-Alert-Dienst: https://warnungen.at-alert.at/
- Offizieller Alertswiss-Dienst: https://www.alert.swiss/
- NWS: https://www.weather.gov/documentation/services-web-alerts
- Natural Earth: https://www.naturalearthdata.com/about/terms-of-use/

## Weitere nationale Adapter – weiterhin offen

Der Zielumfang bleibt die automatische amtliche Bevölkerungsschutzquelle je Land. Diese Version deckt diesen Umfang für DE, AT, CH und BE ab. Sie verkleinert das Ziel nicht auf bloße Wetterwarnungen. Für weitere Länder werden erst verifizierte aktive Meldungen samt Warnfläche und belastbarer Entwarnungssemantik eingebunden.

| Land | Geprüfter Dienst | Stand dieser Version |
| --- | --- | --- |
| Niederlande | NL-Alert / actueel.nl-alert.nl | Die offizielle Website benennt `api.public-warning.app` als Datenquelle. Der Endpunkt lieferte während der Prüfung eine „Site Unavailable“-Seite statt JSON; ein nationaler Adapter wurde deshalb noch nicht aktiviert. MeteoAlarm bleibt aktiv. |
| Frankreich | FR-Alert | Öffentliche Warnhistorie und Schutztexte verifiziert; ein zuverlässiger maschinenlesbarer aktiver Feed samt Warnflächen wurde in dieser Prüfung nicht bestätigt. MeteoAlarm bleibt aktiv. |
| Italien | IT-alert / Protezione Civile | Amtliche Schutztexte verifiziert; kein nationaler aktiver Bevölkerungsschutzfeed in dieser Version integriert. MeteoAlarm bleibt aktiv. |

Sprachregeln begründen für sich allein keine nationale Feed-Abdeckung. Eine vorhandene manuelle Warnintegration kann weiterhin als Ergänzung verwendet werden.

Grundlagen der neuen Textregeln:
- NL-Alert-Nachrichtenbuch: https://www.nl-alert.nl/binaries/nlalert/documenten/richtlijnen/2023/09/01/nl-alert-berichtenboek/Berichtenboek%2Bversie%2Bjuni%2B2023.pdf
- FR-Alert-Beispiel: https://fr-alert.gouv.fr/les-alertes/FR-ALERT.1733392235.90000.0
- Italienischer Zivilschutz: https://rischi.protezionecivile.gov.it/it/industriale/sei-preparato/
- HA-Tracker-Genauigkeit: https://www.home-assistant.io/integrations/device_tracker/


## Deutschland – automatische Zuordnung

### Deutschland – Wetter

Aktuelle Nahmesswerte werden feldweise aus den geografisch nächsten verfügbaren DWD-POI-Stationen zusammengesetzt. Der Live-Katalog mit `Kennung`, `Geog_Breite`, `Geog_Laenge` und `Stationsname` wird direkt unterstützt. Eine Station ohne einen benötigten Wert blockiert dadurch keine näheren Messwerte anderer Stationen. Ein POI-Messwert wird nur verwendet, wenn sein Beobachtungszeitpunkt plausibel und höchstens drei Stunden alt ist. DWD ICON liefert koordinatengenau nur die fehlenden aktuellen Werte sowie den Forecast. Die Diagnose enthält die Quelle je Messgröße einschließlich Stations-ID, Entfernung und – sofern vorhanden – Beobachtungszeit.

### Deutschland – Luftqualität

PM2.5, PM10, NO2, Ozon und SO2 bevorzugen aktuelle reale UBA/Länder-Messstationen. Die Auswahl geschieht pro Schadstoff nach Entfernung unter den Stationen, die aktuell einen Wert liefern. CAMS/Open-Meteo ist nur Fallback für fehlende Stationswerte. CO2 außen kann aus dem koordinatengenauen CAMS-Greenhouse-Gas-Modell ergänzt werden, sofern kein manueller Home-Assistant-Außensensor gesetzt ist.

### Deutschland – Warnungen

Der aktuelle Standort wird primär über den amtlichen **BKG-VG250-WFS** auf die aktuelle Kreisgeometrie und damit den Kreis-ARS aufgelöst. Die ältere BBK-Kreisgeometrie bleibt nur als Kompatibilitätsfallback. NINAs `dashboard/{ARS}.json` grenzt Kandidaten auf diese Region ein. Jede Warnung wird anschließend weiterhin gegen ihre tatsächliche GeoJSON-Warnfläche geprüft. Wenn die regionale Auflösung nicht sicher möglich ist, wird aus Sicherheitsgründen auf den bisherigen deutschlandweiten Aggregator zurückgefallen.


## Außen-CO₂

Ein gültiger eigener Außenfühler hat Vorrang. Beim automatischen Wetter liefert Open-Meteo das koordinatenbezogene CO₂ aus dem CAMS-Treibhausgasmodell. PM₂.₅, PM₁₀, O₃ und NO₂ können aus anderen Modellprodukten stammen. In Deutschland werden verfügbare UBA-Stationsmessungen für die jeweiligen Schadstoffe bevorzugt. Die Luftdaten-API der UBA-Messnetze führt CO als Kohlenmonoxid. [CAMS/Open-Meteo](https://open-meteo.com/en/docs/air-quality-api) · [UBA-Komponenten](https://luftdaten.umweltbundesamt.de/api-proxy/components/json?lang=en)

Bei Prüfabrufen am 30. November 2026 reichten die ICOS-Zeitreihen für Schauinsland (12 m) und Steinkimmen (32 m) jeweils bis 29. November, 23:00 UTC. Die geprüften SmartSMEAR-Kanäle für Hyytiälä, Värriö und Kumpula lieferten am Nachmittag ebenfalls keine geeignete Stunde. Deshalb wird keine dieser Stationen automatisch als Außenwert eines Haushalts eingesetzt. Die ICOS-Werte waren rund 17 Stunden alt. Die Altersgrenze für automatische Luftwerte liegt bei drei Stunden. SmartSMEAR lieferte in 42 Stunden je Kanal keinen numerischen Wert. Die damaligen Anbieterangaben nannten CC BY 4.0. [ICOS-Lizenz](https://www.icos-cp.eu/data-services/data-portal/data-licence) · [SmartSMEAR-Dienstbeschreibung](https://research.csc.fi/eosc-services/smartsmear-ekosysteemin-ja-ilmakehan-vuorovaikutusten-mittausasemien-tietopalvelu/) · [ICOS-Datenprodukt](https://www.icos-cp.eu/data-products/ATM_NRT_CO2_CH4) · [SmartSMEAR](https://smear.avaa.csc.fi/)
