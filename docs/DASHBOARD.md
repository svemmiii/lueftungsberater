# Dashboard-Karten

[← Zur Übersicht](../README.md)

Nach der Installation und einem Neustart erscheinen die Karten im Home-Assistant-Kartenpicker. Du musst dafür keine zusätzlichen Fremd-Karten installieren.

## Lüftungsassistent – Raum

Die Raumkarte zeigt den Raumnamen, die Ampel und die aktuelle Empfehlung. **Rechts steht der tatsächliche Fensterzustand.** Das Symbol ist unabhängig von der Ampelfarbe. Ein Raum mit roter Ampel kann geschlossene Fenster haben.

| Symbol | Bedeutung |
| --- | --- |
| Offenes Fenster | Mindestens ein ausgewählter Kontakt meldet sicher offen. |
| Geschlossenes Fenster | Alle ausgewählten Kontakte melden sicher geschlossen. |
| Gelbes Fragezeichen | Der Zustand ist unsicher, etwa bei einer Datenlücke oder einem veralteten Remote-Abruf. |
| Neutrales Fragezeichen | Es ist kein Fensterkontakt eingerichtet. |

Tippe rechts auf das Symbol oder drücke dort die Eingabe- oder Leertaste. Damit öffnest und schließt du die Details. Das Fenster selbst wird nie gesteuert. Die Detailkarte der Übersicht ist immer ausgeklappt. Hier dient das Symbol nur der Anzeige.

Ein Tipp auf den übrigen Kopf öffnet in der Raumluftansicht die Details und in der Lüftungsansicht den Entitätsdialog. Eine eigene Klickaktion behält Vorrang.

Die Wahl **aufgeklappt oder zugeklappt** bleibt im selben Browserprofil je Raum oder Speicherschlüssel erhalten, auch nach einem Update, einem Neuladen oder einem Neustart. Ist der lokale Speicher gesperrt, kannst du die Karte in der laufenden Ansicht weiter bedienen. Eine Synchronisation zwischen Geräten erfolgt nicht. Der Fensterzustand kommt immer aus den aktuellen Raumdaten.

Technische Hinweise sind in der Warnfarbe des Themes und gestrichelt unterstrichen. Auf einer Remote-Karte kann die Quelle ausgefallene Messfelder ohne lokale Entitätsnamen melden. Ältere Quellen liefern diese Zusatzinformation noch nicht.

Sicherheitsrelevante Informationen sollen dabei nicht verschwinden: **Aktive harte Fenstersperren** mit Sperrgrund und vorhandene Nachtlüftungshinweise bleiben auch im Kompaktmodus sichtbar. Eine reine Entwarnung erscheint nur in der Detailansicht.

Bei lokalen Räumen kannst du echte Messsensoren öffnen, um Home Assistants More-Info- und Verlaufsansicht zu sehen. Erklärungstexte selbst sind keine anklickbaren Messsensoren.

### Hintergrunddeckkraft der Raumkarte

Im visuellen Karteneditor gibt es die Einstellung **Hintergrunddeckkraft**. Standardmäßig wird das Home-Assistant-Theme unverändert verwendet. Wählst du **Manuell**, kannst du den Kartenhintergrund von **0 %** (transparent) bis **100 %** (deckend) einstellen. Nur die jeweilige Raumkarte ist betroffen; Text, Icons und Ampelfarben behalten ihre eigene Deckkraft. Die Einstellung benötigt kein `card-mod`.

## Lüftungsassistent – Übersicht

Die Übersicht zeigt mehrere Räume nebeneinander beziehungsweise untereinander, ohne für jeden Raum dauerhaft eine umfangreiche Detailkarte zu laden. Ein Tipp auf einen Eintrag öffnet dessen vollständige Raumansicht in einem Dialog.

Mehrere lokale oder eingebundene Remote-Installationen können getrennt gruppiert werden. Im Karteneditor legst du fest, welche Instanzen und Räume sichtbar sind und in welcher Reihenfolge sie erscheinen.

## Größe und Hintergrund der Raumkarte

Im Karteneditor heißen die Größen **Klein**, **Mittel** und **Groß**. Vorhandene Konfigurationen mit `compact`, `normal` und `detailed` behalten ihre bisherige Größe.

Im Theme-Modus bestimmt das Theme den Hintergrund. Wähle **Manuell**, um die Deckkraft von 0 bis 100 Prozent einzustellen. Während du den Regler bewegst, reagiert die Vorschau. Die Deckkraft gehört zur Hintergrundfläche. Schrift, Icons und die Kennzeichnung der Fenstersperre behalten ihren Kontrast. Bei transparenten Themes verwendet die manuelle Fläche die primäre Hintergrundfarbe als Basis.

## Zwei Ampelansichten

Die **Lüftungsbedarf-Ampel** bewertet, wie dringend frische Luft gebraucht wird. Die optionale **Lüftungsampel** bewertet stattdessen, wie günstig das Lüften unter den gegenwärtigen Bedingungen ist. Gleiche Farben können darum Unterschiedliches bedeuten; beide Darstellungen greifen auf dieselbe Entscheidung zurück.

Eine **harte Sperre** wird in beiden Ansichten zusätzlich und eindeutig mit einem Schloss gekennzeichnet.

## Messwerte und History

Viele abgeleitete Diagnosewerte erscheinen direkt in der Karte, auch wenn ihre eigenen Hilfs-Entities aus Gründen der Recorder-Datenhygiene deaktiviert sind. Sollen solche Entities als eigenständige Sensoren sichtbar sein, kannst du sie gegebenenfalls aktivieren; die Integration begrenzt ihren Recorder-Verlauf trotzdem.

Für eigene Diagramme gibt es außerdem die [Historienkarte](HISTORIE.md).

[← Zur Übersicht](../README.md)

## Zwei Ampelperspektiven ab v0.12.0

**Raumluft (`room_air`)** ist eine **Fenster-Handlungsampel**: Grün = schließen beziehungsweise geschlossen lassen; Gelb = Lüften möglich/Werte beobachten; Orange = Lüften empfohlen; Rot = dringend lüften. Eine Schließempfehlung kann auch bei weiterhin erhöhter Feuchte Grün anzeigen – das ist kein nachgewiesener Lüftungserfolg.

**Lüftungseignung (`ventilation`)** bewertet die Außenbedingungen: Grün = zum Lüften geeignet; Gelb = eingeschränkt; Orange = eher ungünstig; Rot = sehr ungünstig. **Nicht mit den Raum-Handlungsfarben vertauschen.** Der Modus wird bei Raumkarte, Gesamtübersicht, Remote-Räumen und Recorder-Einträgen berücksichtigt; die aufgezeichnete historische Farbe bleibt die aus der damals gewählten Ansicht.

Vorhandene Automationen können weiterhin `ventilation_status` (native Eignungsfarbe) und `ventilation_recommendation_key` (native Empfehlung) verwenden. Daneben geben `room_status` und `room_recommendation_key` die Raum-Handlung wieder. Der native Zustand des Hauptsensors ist unverändert. Nicht verfügbare Messwerte und ein ausgefallener optionaler Fensterkontakt erscheinen als gelbe Datenhinweise, **ohne** allein die aus anderen Sensoren gewonnene Raumampelfarbe zu ändern. Sicherheitsentscheidungen bleiben in beiden Modi gesperrt.

## Darstellung ab v0.13.0

Öffne den Karteneditor. Ein Profil setzt die drei Größenregler zusammen. Danach kannst du jeden Regler einzeln verschieben. Die Kartengröße verändert Abstände und Innenraum innerhalb der verfügbaren Spalte. Die Schrift folgt dem HA-Theme. Am Sechs-Punkte-Griff ordnest du Einträge per Maus oder nach kurzem Gedrückthalten per Finger neu an. Speichere anschließend die Karte.

In der Hauptkarte kannst du die Stärke des Statusstreifens wählen. Der optionale Rahmen erscheint nur bei ausgeklappter Karte. Eine leichte Tönung, die Reihenfolge von Messwert und Bezeichnung, der Bedienhinweis und die Hervorhebung lassen sich getrennt ändern. Die ausführliche Erklärung wird bei eingeschalteter Begründung wählbar. Unter Allgemein findest du CO₂-Differenz und Fensterzahl. Bei unvollständiger Rückmeldung steht eine bekannte Mindestanzahl für die tatsächlich bestätigten offenen Kontakte. Das Informationssymbol zeigt die Herkunft der zugehörigen Daten.

Die Übersicht fasst auf Wunsch jeden Standort separat zusammen und priorisiert Räume innerhalb ihrer Installation. Bei gleicher Priorität gilt weiterhin die vorhandene Reihenfolge. Bereichssymbole stammen aus Home Assistant. Ist ein Raum nicht mehr erreichbar, wird er gesperrt. Während der kurzen bestehenden Übergangsphase bleiben die letzten Informationen zugänglich.
