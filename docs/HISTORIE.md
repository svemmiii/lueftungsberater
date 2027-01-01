# Historienkarte und Recorder

[← Zur Übersicht](../README.md)

Mit der Historienkarte kannst du nachvollziehen, wie sich das Raumklima entwickelt hat und welche Empfehlung der Lüftungsassistent zum jeweiligen Zeitpunkt angezeigt hat.

## Karte hinzufügen

Wähle im Dashboard die Historienkarte im Kartenpicker oder lege eine manuelle Karte an:

```yaml
type: custom:lueftungsberater-history-card
entity: sensor.dein_lueftungsassistent_raum
hours: 24
metrics:
  - co2_in
  - co2_out
  - humidity_in
  - pm25_out
colors:
  co2_in: "#3c90df"
  humidity_in: "#2eaa8b"
```

Der frühere YAML-Eintrag `perspective: room_air` wird weiter akzeptiert. Für neue Karten kannst du ihn weglassen. Der CSV-Export verwendet den Zeitraum der ausgewählten Karte. Bei mehreren nicht eindeutig unterscheidbaren Karten bleibt der Export gesperrt.

Ersetze `sensor.dein_lueftungsassistent_raum` durch die **tatsächliche Haupt-Entity** deines Raums. Wähle unter `metrics` nur Größen, die für diesen Raum vorhanden beziehungsweise sinnvoll eingerichtet sind. Im visuellen Editor lassen sich Messgrößen, Zeitbereiche und Kurvenfarben auswählen.

## Was wird dargestellt?

- Verfügbare Rohmesswerte aus Home Assistants Recorder
- Auf Wunsch aufgezeichnete, zusätzliche Sensorhistorien ab dem Zeitpunkt der Aktivierung
- Frühere Empfehlungen, sofern sie damals tatsächlich gespeichert wurden
- Farbige Qualitätszonen anhand der für die jeweilige Messgröße aktuell verwendeten Bewertungsgrenzen

Der Diagramm-Cursor zeigt Werte am gewählten Zeitpunkt. Er berechnet die damalige Lüftungsempfehlung nicht im Nachhinein neu. Fehlende alte Messpunkte oder Ampelfarben werden nicht erfunden.

## Einen Zeitpunkt ansehen

Beim Öffnen zeigt die Karte den neuesten verfügbaren Stand. Bewege die Maus über die Kurve oder tippe auf den Graphen. Du kannst den Auswahlbalken auch mit gedrückter Maustaste oder dem Finger verschieben. Die Einzelwerte folgen dem markierten Zeitpunkt. Erreicht die Auswahl den rechten Rand oder bleibt sie fünf Minuten unberührt, erscheint wieder der Live-Stand. Für den temporären Zeitraum stehen 6 Stunden, 24 Stunden, 48 Stunden, 7 Tage und 30 Tage zur Verfügung. Nach der Auswahl zeichnet die Karte den neuen Zeitraum, sobald die benötigten Daten vorliegen.

Der Pfeil **Einzelwerte** unter dem Graphen bestimmt, welche Ansicht beim nächsten Öffnen erscheint. Graph, Raumstatus-Verlauf, Kurvenauswahl, Achsen und Datenhinweise bleiben beim Einklappen sichtbar.

| Manuell gespeicherte Ansicht | Beim Anschauen eines Zeitpunkts | Nach der Rückkehr zum Live-Stand |
| --- | --- | --- |
| Eingeklappt | Einzelwerte zum markierten Zeitpunkt eingeblendet | Einzelwerte wieder eingeklappt |
| Ausgeklappt | Einzelwerte zum markierten Zeitpunkt eingeblendet | Aktuelle Einzelwerte sichtbar |

Die Karte speichert die manuelle Wahl im Browser unter einem eigenen Schlüssel je Dashboardpfad, Kartenposition und Raumentität. Ein erneutes Öffnen derselben Ansicht erhält die Wahl auch nach einem Server- oder Geräte-Neustart, solange die Websitedaten erhalten bleiben. Eine andere Position nach einem Dashboard-Umbau kann einen neuen Schlüssel erhalten. Bei gesperrtem Browserspeicher gilt die Wahl für die geöffnete Karte.

## Erste Aktivierung und Berechtigungen

Eine Vorschau im Karteneditor startet keine Aufzeichnung. Erst die gespeicherten Karten eines Raums bestimmen gemeinsam, welche Messreihen benötigt werden. Die Integration berücksichtigt bereits aufgezeichnete Originalwerte und die Ausschlüsse für deren Quellen im Recorder.

Falls für eine gewünschte Messgröße noch keine eigene Historie existiert, kann die erstmalige Aktivierung einer Aufzeichnung **Administratorrechte** erfordern, da zusätzliche Entities angelegt werden. Bereits aktivierte Historien lassen sich auch von normalen berechtigten Benutzern ansehen.

## Aufbewahrung und Datenhygiene

Für die Planung der Innen-Absolutfeuchte rechnet der Assistent mit 20 Tagen direktem Verlauf. Das ist keine Löschfrist. Für längere Zeiträume kann eine zusätzliche Historienhilfe erforderlich sein. Die Karte bevorzugt im jüngeren, direkt abgedeckten Abschnitt echte Originaldaten, auch wenn eine andere Karte einen längeren Zeitraum benötigt. Ein tatsächlicher Ausfall des Originals bleibt als Lücke sichtbar.

Die verfügbare Dauer für die Hauptempfehlung, die Absolutfeuchte, die letzte bestätigte Lüftung und die Gefahrenanzeige hängt von der Aufzeichnung in Home Assistant ab. Eine Aufbewahrung oder Löschung nach genau 20 Tagen ist nicht garantiert. Die Integration lässt Daten stehen, deren Herkunft sie nicht zweifelsfrei belegen kann.

Bei älteren Installationen können noch überholte Hilfssensoren aus einer früheren Aufzeichnungsvariante vorhanden sein. Entferne einen solchen alten Sensor erst, nachdem du geprüft hast, dass die neue Kurve funktioniert und keine eigenen Dashboards oder Automationen mehr darauf verweisen.

## Wechsel der Außenquelle

Für Ozon, NO₂, PM₂,₅ und PM₁₀ verbindet die Karte die verfügbaren Messungen deines Außensensors und der Modellquelle in zeitlicher Reihenfolge. Diagramm und CSV verwenden dieselbe Reihe. Nur passende Einheiten werden kombiniert. Bei einem Ausfall beider Quellen bleibt eine Lücke.

## Fenster, Datum und Export

- Wähle im Editor die Fensterphasen und stelle die Deckkraft ein. Überlappende Öffnungen ergeben eine zusammenhängende Fläche. Ohne verwertbaren Verlauf ist der Zustand unbekannt. Eine fehlende Markierung allein belegt kein geschlossenes Fenster.
- Wähle einen Kalendertag in der Karte. Die Ansicht folgt der eingestellten Zeitzone und endet heute spätestens zum aktuellen Zeitpunkt. Die Rückkehr zur Liveansicht stellt die vorherige Dauer wieder her.
- Für den CSV-Export öffnest du die Einstellungen der Historienkarte und wartest, bis die Daten vorliegen. Die Datei enthält ausschließlich ausgewählte Reihen aus dem geladenen Zeitraum. Der Dateiname verwendet den lokalen Kalendertag. Während einer Änderung muss die zugehörige Karte ihre neue Konfiguration bereits übernommen haben. Sind mehrere Karten identisch konfiguriert und ist die laufende Karte nicht eindeutig zu erkennen, bleibt der Export gesperrt. Ein am Abfragebeginn übernommener vorheriger Zustand erzeugt keine neue Messzeile. Gleiche Messwerte mit eigenen aufgezeichneten Zeitpunkten bleiben erhalten. UTC-Zeitstempel, Messgröße mit eindeutigem Schlüssel, Wert und Einheit sind durch Semikola getrennt. Lücken bleiben leer. Der Export erzeugt keine neue Aufzeichnung.

## Letzte Karte entfernt

Die Integration prüft konfigurierte Dashboards beim Start und bei Änderungen. Auch verschachtelte, versteckte und bedingt eingeblendete Karten zählen. Das Schließen der App, ein ausgeschaltetes Display oder ein unbesuchtes Dashboard starten keine Frist. Die Aufzeichnung bleibt unabhängig davon aktiv.

Wenn du eine Messreihe auf allen Karten des Raums abwählst, pausiert ihre zusätzliche Aufzeichnung. Solange noch eine gespeicherte Historienkarte für diesen Raum vorhanden ist, bleibt der bisherige Verlauf vor der automatischen Bereinigung durch den Assistenten geschützt.

Die Frist von 24 Stunden beginnt, sobald die Integration belegen kann, dass keine Historienkarte des Raums und keine andere gespeicherte Karte den betreffenden Helfer mehr verwendet. Eine erneute Verwendung setzt die Frist zurück. Die Frist übersteht einen Neustart. Die Integration prüft vor dem Löschauftrag erneut, ob der Helfer ungenutzt ist und die gespeicherten Zustände zu ihm gehören. Bei unklarer Zuordnung, etwa nach einer Wiederverwendung einer Entitäts-ID, bleiben die Daten erhalten. Die Bereinigung garantiert keine Entfernung von Statistiken. Originalsensoren und die allgemeinen Aufbewahrungsregeln von Home Assistant bleiben unberührt.

Wenn sich eine Aufzeichnung keiner eigenen Historienhilfe sicher zuordnen lässt, bleibt die gesamte Reihe bis zur regulären Bereinigung durch Home Assistant erhalten. Das betrifft zum Beispiel leere Zeilen ohne nachvollziehbaren Bezug zum vorherigen Zustand.

Ein Dashboard, das sich nicht vollständig lesen lässt oder dynamisch zusammengesetzt wird, kann die Bereinigung verhindern. Prüfe bei Änderungen an YAML-Dateien die neu geladene Dashboard-Konfiguration. Der nächste Start prüft den Bestand erneut. Eigene Automationen außerhalb von Home Assistant sind für die Integration nicht einsehbar. Wenn du eine interne Hilfe dafür dauerhaft selbst verwendest, mache die Entität in der Entitätsverwaltung sichtbar.
