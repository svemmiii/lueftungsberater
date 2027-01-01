# Änderungen

## v0.13.0 – Alpha

- Karten, Text und Symbole einzeln skalieren. Sortierung per Maus oder durch längeres Halten am Griff anpassen.
- Hauptkarte mit optionalem Rahmen, Statusfläche, ausführlicher Begründung, relevanten Messwerten, CO₂-Differenz und Anzahl offener Kontakte.
- Übersicht nach Handlungsbedarf je Installation sortieren, zusammenfassen und mit Bereichssymbolen anzeigen.
- Historie mit Fensterphasen, Kalendertag, 48-Stunden-Zeitraum, CSV-Export im Editor und gemeinsamer Nutzung identischer Abfragen.
- Vorhandene Aufzeichnungen verwenden. Automatische Bereinigung eigener Historienhilfen nach belegter Entfernung und 24 Stunden Wartezeit.
- Hoher CO₂-Lüftungsbedarf ab 1.400 ppm, Rückschaltung unter 1.350 ppm. Die Einordnung der Messwerte bleibt unverändert.
- Aktiver Empfehlungs-Binärsensor für neue Räume, ausgeblendete interne Hilfen, Testbenachrichtigung und eingeschränkte Diagnosefelder.
- Nur eine weitere Messung der entscheidenden Quelle bestätigt kleine Rückbewegungen. Bei einem Sensorwechsel entfällt der alte CO₂-Wert.
- Wetterdaten behalten je Messgröße ihre ursprüngliche Gültigkeit. Ältere NINA-Meldungen heben neuere Schutzanweisungen auch nach Neustart oder Ortswechsel nicht auf.
- Benachrichtigungen berücksichtigen erfolgreiche Zustellungen je Gruppe. Die Übersicht zeigt bestätigte offene Fenster auch bei ausgefallener Raumtemperatur.
- Stabile Begründungen bei kleinen Schwankungen und durchgängige Historie beim Wechsel zwischen kompatiblen Außenquellen.

## v0.12.3 – Alpha

- Fensterkontakte und Dachfenster lassen sich gemeinsam auswerten. Nur bestätigte Öffnungszeiten zählen für die Mindestdauer.
- Optionaler Empfehlungs-Binärsensor, gespeicherte Kartenansichten und stündlicher Wechsel der Begründungen.
- Präzisere Prüfung der Warngebiete, lokale Kreiszuordnung für NINA und getrennter Bezug der [MeteoAlarm-Geodaten](docs/GEODATEN.md).
- Verlässlicher Abstand zwischen HTTP-Anfragen und bessere Kennzeichnung von Ausfällen in lokalen und entfernten Räumen.

Vielen Dank an @shennig84 für den Vorschlag, Cover als Fensterkontakte zu unterstützen ([#1](https://github.com/svemmiii/lueftungsberater/issues/1)).

[English release notes](docs/RELEASE-NOTES-v0.12.3.md)

## v0.12.2

- CAMS-Daten werden je Messgröße geprüft. Die Diagnose zeigt Quelle und Alter des Außen-CO₂-Werts.
- Die Historienkarte kehrt nach fünf Minuten zur Live-Anzeige zurück. Verwaiste automatische Warnquellen verhindern keine Umbenennung mehr.

## v0.12.1

- Migration auf Konfiguration 1.16 mit Bereinigung früherer Stationseinträge. Die NINA-Gebietsprüfung läuft außerhalb des Event-Loops.
- Abrufzähler im Diagnoseexport, interaktive Historie und Sprachdateien für Deutsch, Englisch und Türkisch.

## v0.12.0 – Alpha

- Raumempfehlung und Eignung der Außenluft haben getrennte Anzeigen. Die Auswertung unterscheidet erfolgreiche, abgebrochene und wirkungslose Lüftungen.
- Passive Belüftung, begrenzte Feuchtehistorie, Geodaten in SQLite und einstellbare Kartendeckkraft.

## v0.11.10

- Stabile Standortzuordnung für feste Zonen und genauere Gültigkeitsprüfung bei beweglichen Standorten.

## v0.11.9

- Gemeinsame Abrufplanung, Stationsauswahl je Messgröße und gebietsbezogene Auswertung amtlicher Warnungen.

[Frühere Veröffentlichungen](https://github.com/svemmiii/lueftungsberater/releases)
