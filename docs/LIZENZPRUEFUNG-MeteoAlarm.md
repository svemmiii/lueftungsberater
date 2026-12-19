# Lokaler Bezug der Warngebiete und Lizenzprüfung

**Stand 15. Dezember 2026 · Lüftungsassistent v0.12.3 Alpha**

**Der automatische Direktabruf ist technisch möglich. Die Nutzungsrechte für dieses konkrete Verfahren sind noch nicht abschließend bestätigt.** Die beiden statischen Verzeichnisse, deren Geometrien und die vollständigen Zuordnungstabellen sind aus der Auslieferung entfernt. Dadurch entfällt die bisher geplante Verteilung einer konvertierten MeteoAlarm-Datenbank über GitHub und HACS. Ob viele selbstständige Installationen die Daten automatisch abrufen, umwandeln, speichern und zur Auswertung verwenden dürfen, ist eine gesonderte Frage. Ich empfehle weiterhin, die öffentliche Veröffentlichung zurückzustellen.

Die einzige mitgelieferte Datenbank enthält 254 Ländergeometrien von [Natural Earth](https://www.naturalearthdata.com/about/terms-of-use/). Alle 254 wurden gegen die Originaldatei geprüft. Die Verwendung ist laut der offiziellen Public-Domain-Erklärung zulässig. Die [Quellennachweise](../custom_components/lueftungsberater/assets/SOURCES.md) dokumentieren Dateistände und Prüfsummen.

## Welche Dateien betroffen sind

Der [Redistribution Hub](https://meteoalarm.org/en/live/page/redistribution-hub#list) verlinkt auf das Dokumentenprojekt von MeteoAlarm. Die folgenden Downloads aus dem [festen Stand vom 13.11.2026](https://gitlab.com/meteoalarm-pm-group/documents/-/tree/b6acb3f8de9d2a34692c9409b54c4fae016bdaec) stimmten beim erneuten Abruf bytegenau mit den beim Datenbankaufbau verwendeten Dateien überein.

| Datensatz | SHA-256 |
| --- | --- |
| [MeteoAlarm_Geocodes_2026_11_13.json](https://gitlab.com/meteoalarm-pm-group/documents/-/raw/b6acb3f8de9d2a34692c9409b54c4fae016bdaec/MeteoAlarm_Geocodes_2026_11_13.json) | `28a09e1193b55b036c52226b91f225e6fbddb578d8505a1dad5e8991b34c53a6` |
| [MeteoAlarm_Geocodes-Aliases_2026_11_13.csv](https://gitlab.com/meteoalarm-pm-group/documents/-/raw/b6acb3f8de9d2a34692c9409b54c4fae016bdaec/MeteoAlarm_Geocodes-Aliases_2026_11_13.csv) | `0a9f7cec4e525118fee2101f453b185359ab08e4747a60c872497ded7e631ff7` |

Erst auf dem jeweiligen HA-System entsteht eine eigene Datenbank mit 2.019 Geometrien und 1.811 Aliasen. Der Dienst liefert beide Dateien derzeit ohne Schlüssel oder Registrierung. Die [GitLab-Dokumentation](https://docs.gitlab.com/api/repository_files/) beschreibt den technischen Zugriff auf öffentliche Projekte ohne Anmeldung. Sie beantwortet nicht die Lizenzfrage der darin bereitgestellten Daten. Die Integration nutzt die festen Raw-URLs aus dem offiziellen Projekt. Es gibt keine automatische Suche nach neuen Dateien.

Die öffentlich verteilbare Programmstruktur enthält technische Prüfsummen, Zähler, einzelne Testbeispiele und Regeln für die lokale Behandlung mehrdeutiger Flächen. Diese Regeln bestehen aus ganzzahligen Positionen innerhalb der erst lokal vorliegenden Originale. Es sind keine Koordinaten der Warngebiete oder nachnutzbaren Gebietsverzeichnisse enthalten. Auch die Zulässigkeit dieser Prüfhilfen ist Gegenstand der Anfrage.

## Was die Quellen belegen

| Fundstelle | Einordnung für diese Ausgabe |
| --- | --- |
| [API-Portal](https://api.meteoalarm.org/) und [Metadata API](https://api.meteoalarm.org/metadata/v1) | Beide Seiten verlinken im Fußbereich auf [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.de). Diese Lizenz erlaubt Weitergabe und Bearbeitung des jeweils erfassten Materials unter ihren Bedingungen. Beide konkreten GitLab-Downloads sind dort nicht ausdrücklich als Lizenzgegenstand bezeichnet. Auch die [OpenAPI-Beschreibung](https://api.meteoalarm.org/metadata/v1/docs/openapi.yaml) weist ihnen keine Lizenz zu. |
| [Nutzungsbedingungen](https://meteoalarm.org/en/live/page/terms-and-conditions#list), [englischer Originaltext aus dem Seiteninhalt](https://cms-visualization.meteoalarm.org/api/v1/content-pages/terms-and-conditions?locale=en), Fassung vom 15.03.2024 | Die Definitionen unterscheiden CAP-Warninformationen von weiteren Inhalten, zu denen ausdrücklich Karten und herunterladbare Daten zählen. § 4 ordnet die Rechte an gemeinschaftlich erstellten Inhalten EUMETNET zu und beschreibt eine Nutzungserlaubnis für die teilnehmenden Dienste. Eine entsprechende allgemeine Erlaubnis für externe Projekte ist dort nicht ausgewiesen. |
| § 5 derselben Bedingungen | Beschreibt die Weitergabe von Warninformationen zu CC BY 4.0 entsprechenden Bedingungen mit zusätzlichen Vorgaben, etwa zu Quelle, Ausgabezeit, Link, Originalmeldung, Verzögerung und Hinweistext. Daraus lässt sich keine eindeutige Zusage für vollständige statische Gebietsverzeichnisse ableiten. Die Frage, welche Anforderungen für die Anzeige aktueller Warnungen gelten, ist separat zu betrachten. |
| [MeteoAlarm Redistribution Guide](https://drive.google.com/file/d/18ExnDDvakvIIvRrl0BFfFQQoG75qmPmS/view?usp=sharing), Version 1.0, Oktober 2024, Abschnitt 1 und Anhang | Verweist auf die Bedingungen für die Weiterverbreitung. Keine gesonderte eindeutige Lizenzzuweisung für diese beiden statischen Datensätze gefunden. |
| [GitLab-Projekt](https://gitlab.com/meteoalarm-pm-group/documents), [Projektmetadaten](https://gitlab.com/api/v4/projects/72863924?license=true), README und Verzeichnisse im untersuchten Stand | Keine für die beiden Dateien eindeutig zutreffende Lizenzangabe gefunden. Das fehlende Lizenzfeld bei GitLab beweist für sich genommen kein Verbot. |

## Was vor einer Veröffentlichung noch fehlt

Erbeten wird eine eindeutige Zuordnung der geltenden Lizenz oder eine schriftliche Bestätigung von EUMETNET für den automatisierten Abruf aus dem offiziellen Projekt, die lokale Übernahme und dauerhafte Verarbeitung auf HA-Systemen, automatisierte Tests, spätere geprüfte Stände und die mitgelieferten abstrakten Prüfhilfen. Zu klären sind außerdem die Anforderungen an Quellenhinweise, eventuelle Abrufgrenzen und die getrennten Pflichten bei der Anzeige von Warnmeldungen. Die Möglichkeit einer früheren Weitergabe in Git-Historien oder Releases wurde durch den lokalen Umbau nicht verändert.

[GeoSphere Austria](https://meteoalarm.org/en/live/page/contact) betreut MeteoAlarm für EUMETNET. Die [Kontaktseite](https://cms-visualization.meteoalarm.org/api/v1/content-pages/contact?locale=en) und der englische Bedingungstext nennen [meteoalarm@geosphere.at](mailto:meteoalarm@geosphere.at). Der beigefügte Entwurf wurde nicht versendet. Es liegt keine Antwort des Rechteinhabers vor.

### Prüfsummen der eingesehenen Nachweise

Die Prüfsummen beziehen sich auf die beim Abruf erhaltenen Dateibytes. Dynamische Seiten können sich ändern.

| Nachweis | SHA-256 |
| --- | --- |
| Englischer Bedingungstext als CMS-JSON | `31cd1e308d24a45975372ab1b4c15b6e99663383dacc55ec1637c61201c010a5` |
| [Redistribution Hub als CMS-JSON](https://cms-visualization.meteoalarm.org/api/v1/content-pages/redistribution-hub?locale=en) | `7b617bd3c2b990bc5707635e2b289dbe1a2fd32fcb8ff0463e6a50bca7e8a8c2` |
| Redistribution Guide als PDF | `2d751c0652a7aba06cfcf35f854486a5a947818e56f05b3bc65cdf80ea3efda8` |
| Metadata API als OpenAPI-YAML | `2e12b75039276539937c7d59f9fcb52e4396635269eb0b99af80975a8bb40589` |
