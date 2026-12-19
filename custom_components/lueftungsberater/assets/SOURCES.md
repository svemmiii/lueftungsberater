# Geografische Daten des Lüftungsassistenten v0.12.3 Alpha

## Im Paket enthalten

**Made with Natural Earth.** Die Datei `countries.sqlite` dient allein zur Ländererkennung. Die einzige Nutzdatentabelle `country` enthält die 254 unveränderten Zeilen des bisherigen Länderbestands. Jede Geometrie stimmt mit der entsprechenden Fläche in [Natural Earth 1:10m Admin 0 Countries](https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_10m_admin_0_countries.geojson) überein. Alle Versionen der Karten sind laut [Nutzungsbedingungen](https://www.naturalearthdata.com/about/terms-of-use/) gemeinfrei. Der Datensatz ist keine verbindliche Grenzfestlegung.

- Ursprünglicher Bezug laut Vorgängerdokumentation am 02.10.2026. Abgleich am 15.12.2026 mit der [Originaldatei](https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_admin_0_countries.geojson), SHA-256 `239eec57ac17f100a11e2536cffc56752c318b50ae765b0918ff7aab4ce8f255`.
- SHA-256 der neu erstellten reinen Länderdatei `4b743f824a03f257007d75986bfa49df5fcc0ff55f11ed0b115af734693feaac`. Sie wurde in einer leeren Datenbank neu angelegt. Es verbleiben keine freien Seiten aus dem früheren Warngebietsbestand.
- `topology.json` enthält technische Prüfanweisungen für 31 mehrdeutige Geometrien. Die Werte sind SHA-256-Schlüssel und ganzzahlige Positionen von Stützpunkten oder Kanten im später geladenen Original. Es sind weder Grenzkoordinaten noch Gebietskennungen oder Aliasziele enthalten. Die ausgewählten Punkte und Schnittpunkte entstehen erst lokal. Die Datei ist an den geprüften Stand gebunden. SHA-256 `322724f47b782210ecf680a4170fa92e65a50c12b747d83a66b5bdb05ba3ba34`.

## Deutsche Warngebiete auf Kreisbasis

**Quelle © Deutscher Wetterdienst (DWD), [GeoServer WFS 2.0](https://maps.dwd.de/geoserver/wfs?service=WFS&version=2.0.0&request=GetCapabilities), [Warngebiete_Kreise](https://maps.dwd.de/geoserver/wfs?service=WFS&version=2.0.0&request=GetFeature&typeNames=dwd:Warngebiete_Kreise&outputFormat=application/json).** Abruf am 15.12.2026. Geobasisdaten laut allen 402 Objekten © GeoBasis-DE / [BKG](https://www.bkg.bund.de) 2021 (Daten modifiziert). Die allgemeine WFS-Beschreibung nennt abweichend 2019. Der Abrufzeitpunkt ist kein Vermessungsdatum.

Der WFS verweist unter `AccessConstraints` auf die [rechtlichen Hinweise des DWD](https://www.dwd.de/copyright). Für frei zugängliche Geodaten und Geodatendienste nennt der DWD [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) mit Quellenvermerk. Die vorgenannten Rechte- und Bearbeitungshinweise bei Weitergabe mitführen. Keine amtliche Empfehlung oder Abnahme dieses Programms durch den DWD.

- `dwd/kreise.sqlite` enthält ausschließlich den Schlüssel `WARNCELLID`, die Geometrie und pro Datensatz eine Prüfsumme. Die Umwandlung mit `tools/build_dwd_districts.py` entfernt übrige Eigenschaften, vereinheitlicht die JSON-Schreibweise und komprimiert verlustfrei. Keine Vereinfachung der Grenzen und keine Schätzung von Nachfolgern.
- WFS-Antwort mit serverseitigen Feature-IDs, SHA-256 `d9ef44861e3312de2f642b2cc62223ea52ceddf747298f50bac1da74b3813dd2`. Für den Nachbau sind die 402 Kennungen und Geometrien maßgeblich. Ihr kanonischer SHA-256 ist `ae07a8fa984462db3328a3b3aae076beca9743e1bb16ea88437ae25f24525526`. Die ausgelieferte SQLite-Datei hat SHA-256 `ea9b00ca52c0b3c9642f60ce28b1bcae2526f15b9a3f060e7c638cfa02042a21`.
- Diese Quelle beschreibt die Warngebiete des DWD auf Kreisbasis. Kennungen anderer Ebenen wie Gemeinden werden nicht durch Abschneiden von Ziffern in Kreise umgedeutet. Der DWD-Bestand ist unabhängig vom nachfolgenden MeteoAlarm-Datensatz.

## Lokal nach Bedarf

**EUMETNET – MeteoAlarm**, betreut durch GeoSphere Austria. Der [Redistribution Hub](https://meteoalarm.org/en/live/page/redistribution-hub#list) verweist auf das [Dokumentenprojekt](https://gitlab.com/meteoalarm-pm-group/documents). Die Integration verwendet den zusammengehörigen Stand vom **13. November 2026** an der festen Revision `b6acb3f8de9d2a34692c9409b54c4fae016bdaec`. Beide Originale wurden am 15.12.2026 ohne Anmeldung abgerufen.

| Direktquelle | Bytes | SHA-256 |
| --- | ---: | --- |
| [Geometrien](https://gitlab.com/meteoalarm-pm-group/documents/-/raw/b6acb3f8de9d2a34692c9409b54c4fae016bdaec/MeteoAlarm_Geocodes_2026_11_13.json) | 31.473.299 | `28a09e1193b55b036c52226b91f225e6fbddb578d8505a1dad5e8991b34c53a6` |
| [Zuordnungen](https://gitlab.com/meteoalarm-pm-group/documents/-/raw/b6acb3f8de9d2a34692c9409b54c4fae016bdaec/MeteoAlarm_Geocodes-Aliases_2026_11_13.csv) | 39.470 | `0a9f7cec4e525118fee2101f453b185359ab08e4747a60c872497ded7e631ff7` |

Die Originaldateien und die Warngebietsdatenbank werden nicht mitgeliefert. Ausschließlich ein tatsächlicher MeteoAlarm-Abruf stößt die Bereitstellung an. Für die beiden festen URLs werden keine Koordinaten, Zugangsdaten oder Suchparameter angefügt. Der Dienst sieht die übliche IP-Adresse des Abrufs. Die örtliche Auswertung der Gebiete bleibt in Home Assistant.

Die lokale Datei `.storage/lueftungsberater_geodata/regions.sqlite` umfasst 2.019 EMMA-Gebiete und 1.811 typisierte Aliase. Die beim Import geprüfte logische SHA-256 über Originalgeometrien, Unsicherheitsmarkierungen und Zuordnungen lautet `c2203d8a5fe30ab7a0dae62b4c3237c2ff64a40d561163752ed3651ae4edcdf1`. Die bisherigen 71 ungeklärten Verweise auf 68 frühere Ziele bleiben unaufgelöst. Die Datenbank enthält keine erfundenen Nachfolger. Das [MeteoAlarm-CAP-Profil 2.0](https://gitlab.com/meteoalarm-pm-group/documents/-/raw/master/MeteoAlarm_CAP_Profile_v2.0.pdf?inline=true), insbesondere 2.2.22 und 2.3, beschreibt die Auswahl zwischen Polygon und Kennung.

## Nutzungsbedingungen

Stand 15.12.2026. Das [API-Portal](https://api.meteoalarm.org/metadata/v1) verlinkt auf [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Die englischen [Nutzungsbedingungen](https://meteoalarm.org/en/live/page/terms-and-conditions#list) unterscheiden Warninformationen von weiteren Inhalten, darunter Downloads. Die technische Abrufbarkeit der beiden Dateien ist bestätigt. Eine eindeutige Erlaubnis für den automatisierten Abruf durch viele Installationen, die dauerhafte lokale Speicherung und Umwandlung in SQLite ist noch offen. Das gilt auch für den genauen Umfang zulässiger abgeleiteter Prüfhilfen. Die MIT-Lizenz des Programmcodes erteilt keine zusätzlichen Rechte an fremden Daten. Die [Lizenzprüfung](../../../docs/LIZENZPRUEFUNG-MeteoAlarm.md) dokumentiert den Prüfstand. Vor öffentlicher Freigabe mit [MeteoAlarm](mailto:meteoalarm@geosphere.at) klären.

Für die Darstellung oder Weiterverbreitung von Warninformationen sind die Vorgaben aus § 5 gesondert zu prüfen, darunter Herausgeber, Ausgabezeit, Link zur [Originalquelle](https://meteoalarm.org/en/live/), bei Änderungen zusätzlich das Original, zeitliche Aktualität und der vorgeschriebene Verzögerungshinweis.
