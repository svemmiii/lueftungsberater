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

Die Karte ordnet die verfügbaren Außenwerte nach Messzeit und kombiniert nur passende Einheiten. Diagramm, Zeitcursor und CSV verwenden dieselbe Reihe. Orange markiert eine aufgezeichnete Unterbrechung nach einem gültigen Wert, bis wieder eine Quelle liefert. Ein stiller Sensor oder ein fehlgeschlagener Abruf allein belegt keinen Ausfall.

Wenn Home Assistant zwei unterschiedliche Außenwerte auf denselben Zeitraumstart setzt, prüft die Karte zuerst den Verlauf im Speicher. Fehlt die Reihenfolge, liest sie bis zu 24 Stunden früheren lokalen Verlauf. Quellen mit gleichem zulässigem Beginn werden gemeinsam abgefragt. Bleibt die Reihenfolge unklar, beginnt die Kurve mit dem ersten belegten Messwert. Übernommene Anfangswerte zählen im CSV-Export nie als neue Messungen.

Ältere Historienhelfer konnten Messungen des Außensensors zeitversetzt kopieren. Die Karte fasst solche Paare beim Lesen zusammen, wenn Raum, Messgröße und Einheiten passen, die Direktquelle feststeht und mindestens zwei Messungen in derselben Reihenfolge mit jeweils höchstens fünf Sekunden Versatz wiederkehren. Es darf kein anderer Messwert dazwischenliegen. Gekennzeichnete Ersatzquellen und eigenständige Direktmessungen bleiben erhalten, auch bei gleichem Zahlenwert.

Ohne gespeicherte Quellkennung bleibt die Zuordnung eine Näherung. Einzelne verspätete Kopien können daher weiterhin sichtbar sein. Die Karte ändert keine Recorder-Daten und ergänzt keine fehlenden Messungen.

## Fenster, Datum und Export

- Wähle im Editor die Fensterphasen und stelle die Deckkraft ein. Überlappende Öffnungen ergeben eine zusammenhängende Fläche. Ohne verwertbaren Verlauf ist der Zustand unbekannt. Eine fehlende Markierung allein belegt kein geschlossenes Fenster.
- Wähle einen Kalendertag in der Karte. Die Ansicht folgt der eingestellten Zeitzone und endet heute spätestens zum aktuellen Zeitpunkt. Die Rückkehr zur Liveansicht stellt die vorherige Dauer wieder her.
- Öffne zum CSV-Export die Einstellungen der Historienkarte. Am Exportknopf siehst du die verwendete Ansicht, den Tag oder die Dauer und die Zeitzone. Solange du nichts änderst, gilt die Auswahl auf dem Dashboard, auch bei einem vorübergehend gewählten Zeitraum. Bei einer neuen Karte, einer Änderung im Editor oder einer Zeitwahl in der Vorschau gilt deren angezeigter Zeitraum.
- Warte, bis die Daten geladen sind. Der Editor meldet getrennt, wenn die Ansicht fehlt oder mehrdeutig ist, der Abruf noch läuft oder fehlgeschlagen ist oder der Zeitraum keine Messwerte enthält. Bei unklarer Zuordnung wird keine Datei ausgegeben.
- Die CSV enthält die ausgewählten Reihen. Der Dateiname verwendet den lokalen Kalendertag, die Messzeiten stehen in UTC. Semikolons trennen Zeitpunkt, Messgröße mit Schlüssel, Wert und Einheit. Ein vom Vortag übernommener Zustand erzeugt keine neue Messzeile. Unbekannte Werte bleiben leer. Der Export löst keine Aufzeichnung aus.

## Letzte Karte entfernt

Die Integration prüft konfigurierte Dashboards beim Start und bei Änderungen. Auch verschachtelte, versteckte und bedingt eingeblendete Karten zählen. Das Schließen der App, ein ausgeschaltetes Display oder ein unbesuchtes Dashboard starten keine Frist. Die Aufzeichnung bleibt unabhängig davon aktiv.

Wenn du eine Messreihe auf allen Karten des Raums abwählst, pausiert ihre zusätzliche Aufzeichnung. Solange noch eine gespeicherte Historienkarte für diesen Raum vorhanden ist, bleibt der bisherige Verlauf vor der automatischen Bereinigung durch den Assistenten geschützt.

Die Frist von 24 Stunden beginnt, sobald die Integration belegen kann, dass keine Historienkarte des Raums und keine andere gespeicherte Karte den betreffenden Helfer mehr verwendet. Eine erneute Verwendung setzt die Frist zurück. Die Frist übersteht einen Neustart. Die Integration prüft vor dem Löschauftrag erneut, ob der Helfer ungenutzt ist und die gespeicherten Zustände zu ihm gehören. Bei unklarer Zuordnung, etwa nach einer Wiederverwendung einer Entitäts-ID, bleiben die Daten erhalten. Die Bereinigung garantiert keine Entfernung von Statistiken. Originalsensoren und die allgemeinen Aufbewahrungsregeln von Home Assistant bleiben unberührt.

Wenn sich eine Aufzeichnung keiner eigenen Historienhilfe sicher zuordnen lässt, bleibt die gesamte Reihe bis zur regulären Bereinigung durch Home Assistant erhalten. Das betrifft zum Beispiel leere Zeilen ohne nachvollziehbaren Bezug zum vorherigen Zustand.

Kann die Integration ein Dashboard nicht lesen, zeichnet sie für die übrigen erkannten Karten weiter auf. Die Bereinigung pausiert. Das Protokoll nennt das betroffene Dashboard. Die Integration prüft es nach fünf Sekunden erneut und verdoppelt bei wiederholten Fehlern den Abstand bis auf zehn Minuten. Sobald alle Dashboards wieder lesbar sind, beginnt für nachweislich ungenutzte Helfer eine neue Frist von 24 Stunden. Auch dynamisch zusammengesetzte Karten können die Bereinigung verhindern. Eigene Automationen außerhalb von Home Assistant sind für die Integration nicht einsehbar. Wenn du eine interne Hilfe dafür dauerhaft selbst verwendest, mache die Entität in der Entitätsverwaltung sichtbar.
