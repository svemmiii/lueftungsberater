# Geodaten ab v0.12.3 Alpha

## Was geschieht nach dem Update?

Bestehende Einträge, Räume und Standorte bleiben eingerichtet. Für den neuen Datenweg gibt es keinen Schalter und keinen Konfigurationsschritt. Die Ländererkennung funktioniert mit dem Paket auch offline. Solange ausschließlich NINA, NWS, manuelle Warnquellen oder reine Remote-Empfänger genutzt werden, entsteht kein MeteoAlarm-Download. Dasselbe gilt, wenn der Standort ungültig ist oder automatische Warnungen aus sind.

NINA kann `WARNCELLID` für die 402 mitgelieferten DWD-Kreiswarngebiete auch beim ersten Start unterscheiden. Die tatsächliche Warnfläche aus NINA wird weiterhin am Standort geprüft. Bei unterschiedlichen Teilflächen reicht die gemeinsame Fläche nicht als Beleg für eine bestimmte Teilmeldung. Fehlt eine passende Geometrie, bleibt deren Zuordnung ungewiss. Eine vorhandene geprüfte Europa-Datei lässt sich bei Bedarf auch aus NINA heraus lesen. Dabei beginnt kein Download.

Der erste reguläre MeteoAlarm-Abruf startet eine systemweite Hintergrundaufgabe. Das kann bei einem Wohnmobil erst während einer Fahrt ins Ausland passieren. Die Aufgabe prüft zunächst den lokalen Bestand. Ist die freigegebene technische Ausgabe bereits intakt, wird sie weiterverwendet. Eine noch vorhandene, exakt passende CAPFIX-Datei kann übernommen werden. Hat HACS den gesamten Integrationsordner ersetzt, funktioniert der Neuaufbau unabhängig davon. Die ältere Datenbank mit fehlenden Zielregionen ist als Ersatz für den geprüften Stand ungeeignet.

Fehlen die Daten, werden zwei feste Dateien vom [offiziellen Dokumentenprojekt](https://gitlab.com/meteoalarm-pm-group/documents) geladen. Sie haben zusammen 31.512.769 Bytes vor einer möglichen HTTP-Komprimierung. Diese Anfragen enthalten keine Standortkoordinaten. Die laufende Bewertung von Innenraumwerten muss nicht auf den Download warten. Verwendbare direkt übermittelte Polygone und Kreise bleiben auswertbar. Eine Meldung, die ausschließlich eine noch nicht auflösbare Gebietskennung enthält, bleibt ungeklärt. Die Karte kennzeichnet technische Hinweise mit der Warnfarbe des Themes und einer gestrichelten Unterstreichung. Die Behandlung bestehender Sperren und deren fachliche Fristen bleiben unverändert.

Zuerst wird die kleine CSV geprüft. Für noch nicht zuordenbare Gebietskennungen werden je Feed höchstens vier neue Detailtexte angefordert. Für bestätigte Treffer und Links ohne vorgelagerte Gebietskennung gilt diese Grenze nicht. Wird die Datenbank während eines Abrufs oder danach verfügbar, wertet der automatische Abruf noch aktuelle Rohtexte lokal am selben Standort neu aus. Auch nach dem geprüften Wechsel auf eine andere Ausgabe werden zuvor erfolgreiche Zuordnungen für die noch aktive Standortgeneration lokal neu geprüft. Fehlt ein benötigter Detailtext, bleibt die Unsicherheit bis zur nächsten regulären Auswertung bestehen. Es gibt keinen zusätzlichen Warnabruf, keine Kartenabfrage im Dauerbetrieb und keine ungeprüfte Übernahme einer neuen Version. Bei einem Ortswechsel wertet das bestehende GPS-Verfahren den neuen Standort aus. Bereits vorhandene Geodaten bleiben verwendbar.

## Speicher und Ausfallsicherheit

Die Datei `.storage/lueftungsberater_geodata/regions.sqlite` liegt im Konfigurationsverzeichnis von Home Assistant und bleibt von einem normalen Austausch des HACS-Ordners getrennt. Eine Datenbank gilt für alle lokalen Instanzen und Räume. Aktive Leser verwenden kurzlebige, unveränderliche SQLite-Verbindungen im schreibgeschützten Modus. Der LRU-Cache speichert höchstens 48 abgefragte Geometrien. Die Länderkarte hat eine separate räumliche Vorauswahl. Ein Cache-Wechsel trennt die Daten verschiedener Generationen.

Die Quelldateien und die neue Datenbank liegen während des Aufbaus kurzzeitig im selben Speicherbereich. Im Labor brauchte der Neuaufbau rund 45,74 MB für die beiden Quelldateien und die neue Datenbank zusammen, zuzüglich des SQLite-Journals, Dateisystem-Overheads und gegebenenfalls des bisherigen Bestands. Im Paket liegen die Länderkarte und die DWD-Kreiswarngebiete. In der HA-Ablage verbleibt bei Bedarf die lokale MeteoAlarm-Datenbank. Bei einer Sicherung des HA-Konfigurationsordners kann diese Datei die Sicherung entsprechend vergrößern.

Die Anwendung prüft Dateilängen, SHA-256, Kennungen, Fremdschlüssel, Anzahl und einen unabhängigen gemeinsamen Prüfwert für alle Geometrien, Markierungen und Zuordnungen. Erst danach wird die neue SQLite-Datei atomar umbenannt. Hat ein Stromausfall temporäre Dateien hinterlassen, werden sie bei der nächsten Bereitstellung im eigenen Arbeitsverzeichnis bereinigt. Bei einem abgebrochenen Update bleibt die bisherige geprüfte Ausgabe nutzbar. Eine beschädigte Datenbank liefert keinen sicheren Ausschluss.

Bei einer Störung wird zunächst nach 5 Minuten, später nach 15 Minuten, 1 Stunde und bis zu 6 Stunden ein erneuter Versuch bei einem ohnehin anstehenden MeteoAlarm-Abruf zugelassen. Bei einem Integritätsfehler beträgt die Wartezeit 6 Stunden. Eine erkannte Wiederkehr der Feed-Verbindung kann die Wartezeit verkürzen. Es gibt höchstens vier Downloadversuche innerhalb von 24 Stunden pro laufender HA-Instanz. Der Zähler liegt im Arbeitsspeicher. Ein Neustart setzt ihn zurück. Auch Erfolge zählen. Eine zwischenzeitlich aus der Sicherung wiederhergestellte Datei kann jederzeit beim nächsten regulären Abruf gelesen werden. Schreibrechte und ein freier Downloadversuch sind dafür entbehrlich.

## Technische Pflege

Die freigegebene technische Version wird in `region_snapshot.py` durch Datum, feste Git-Revision, Dateilängen, Quell- und Ergebnisprüfsummen, Zähler und Topologieprüfung bestimmt. Bei einem neuen Datenstand zuerst beide Dateien gemeinsam und die Grenzfälle prüfen. Die zugehörigen Regeln, Prüfsummen und Zähler neu erzeugen und prüfen. Frühere kompatible Versionen im Verzeichnis `APPROVED` erhalten, die ursprüngliche CAPFIX-Ausgabe an erster Position belassen und `CURRENT` auf den neuen Stand setzen. Bei einer Änderung des SQLite-Schemas ist eine eigene Migration erforderlich. Die Versionsumschaltung geschieht beim nächsten tatsächlichen Bedarf.

Siehe [Quellen](../custom_components/lueftungsberater/assets/SOURCES.md) und [offene Nutzungserlaubnis](LIZENZPRUEFUNG-MeteoAlarm.md). Dieser Stand ist für private Prüfungen bestimmt.

## Tests für die Entwicklung

In einer Python-3.14-Umgebung mit passendem Home-Assistant-Testpaket aus dem Projektverzeichnis ausführen. Die beiden Quelldateien können für Offline-Tests unter ihren Originalnamen lokal bereitliegen. Ohne `--sources` holt das Hilfsprogramm die festen Originale, sofern die geprüfte Testdatenbank fehlt. Endnutzer benötigen keinen dieser Schritte.

```sh
python tools/prepare_region_tests.py --sources ../quellen
python -m pytest -q tests
```

Die historischen Register werden bewusst nicht veröffentlicht. Für einen vollständigen Abnahmevergleich ist zusätzlich die unverändert privat entpackte CAPFIX-Ausgabe erforderlich. Der folgende Aufruf führt die historischen Prüfungen und den Übernahmetest ausdrücklich mit aus. Die Angaben zum Installationsverzeichnis setzt der Testlauf. Die Tests stellen keine Benutzerkonfiguration dar.

```sh
export LB_CAPFIX_ROOT="$(realpath ../capfix)"
export LB_REGION_DB="$(realpath .geotests/regions.sqlite)"
python -m pytest -q -p no:cacheprovider tests/test_*.py tests/capfix_history.py
python tools/check_status_upgrade.py "$LB_CAPFIX_ROOT" ../quellen airing_status
python tools/benchmark_region_start.py .
python tools/benchmark_warning_geodata.py "$LB_CAPFIX_ROOT" . --rounds 3
```

Bei einer frischen CAPFIX-Installation im Zweiraumtest fehlen in der Registry die beiden optionalen Lüftungsstatussensoren. Der ergänzende Test verlangt exakt diese zwei fehlenden Einträge, jeweils standardmäßig deaktiviert. Er vergleicht zusätzlich die internen Registry-IDs und den Aktivierungszustand. Für v0.12.2 mit demselben Testaufbau lautet das letzte Argument `ventilation_recommended`. Für Ausgangsstände mit vollständiger Registry bleibt `python tools/check_region_upgrade.py ../vollstaendiger-stand ../quellen` der Test auf vollständige Gleichheit. Alle drei Varianten verwenden temporäre Testverzeichnisse.

Die beiden zugehörigen GitHub-Workflows bereiten einen lokalen temporären Testbestand vor. Sie veröffentlichen keine Datenartefakte. Die öffentlichen Prüfungen benötigen keine private CAPFIX-Ausgabe. Der historische Zusatzvergleich setzt diese voraus.
