# Installation und Einrichtung

[← Zur Übersicht](../README.md)

## Voraussetzungen

- Home Assistant **2026.6.0 oder neuer**
- Für jeden Raum ein Sensor für **Innentemperatur** und **relative Luftfeuchtigkeit**
- Optional CO₂-Sensor, Fenster-/Türkontakte, Thermostat, Oberflächentemperatur- und weitere Luftsensoren

Ein separater Wetterdienst oder eine Warnintegration ist für den Standardstart nicht nötig, sofern für deinen Standort automatische Quellen unterstützt werden. Außerhalb der abgedeckten Warnregionen funktioniert die normale Lüftungsberatung trotzdem weiter.

## Installation aus dem Community-Katalog

1. Öffne in Home Assistant ab **2026.11** den **Marketplace** unter **Einstellungen**. Auf **2026.6 bis 2026.10** öffnest du das eingerichtete **HACS**.
2. Suche nach **Lüftungsassistent** und öffne den Katalogeintrag. [Direkt in meinem Home Assistant öffnen](https://my.home-assistant.io/redirect/hacs_repository/?owner=svemmiii&repository=lueftungsberater&category=integration)
3. Installiere die Integration und starte Home Assistant neu.
4. Wähle **Einstellungen → Geräte & Dienste → Integration hinzufügen → Lüftungsassistent**.

Das Repository ist im gemeinsamen Community-Katalog gelistet. [Marketplace](https://www.home-assistant.io/integrations/marketplace/) · [HACS-Katalog](https://github.com/hacs/default/blob/master/integration)

## Ersten Assistenten einrichten

Beim Anlegen der lokalen Installation legst du zunächst die gemeinsamen Einstellungen fest:

- **Wetterquelle:** `Automatisch` oder eine eigene Home-Assistant-`weather.*`-Entity.
- **Warnquelle:** `Automatisch`, eine eigene Warnintegration oder – wo angeboten – die Kombination aus beidem.
- **Ampel:** Lüftungsbedarf oder Lüftungsampel. Die Entscheidung selbst ist für beide identisch; nur die Blickrichtung der Anzeige ändert sich.
- **Zusätzliche Außensensoren:** Beispielsweise Temperatur, Feuchte, Schadstoffe oder CO₂ direkt am Gebäude.
- **Benachrichtigungen:** Optional eine `notify`-Entity und die gewünschten Ereignisse.

Beim Umbenennen reicht es, den Namen zu ändern und zu speichern. Wurde eine früher gewählte Warnintegration entfernt, bereinigt die automatische Warnquellenauswahl die ungenutzte Referenz beim Speichern. Bei manueller oder kombinierter Auswahl zeigt der Dialog an, dass eine neue Warnquelle gewählt werden muss. Ein vorübergehend entladener Eintrag behält seine Zuordnung.

Wenn ein eigener Außensensor ausfällt, kann für einzelne Werte eine gültige Wetterquelle einspringen. Die Raumkarte kennzeichnet diesen Fallback am jeweiligen Wert.

## Räume hinzufügen

Lege anschließend pro Raum die benötigten Innen-Sensoren fest. Optional kannst du einen bestehenden **Home-Assistant-Bereich**, einen eigenen Raumnamen, CO₂, Fenster-/Türkontakte, ein Thermostat, eine Solltemperatur und einen Oberflächentemperatursensor ergänzen.

Die Einstellungen sind im Einrichtungsdialog thematisch unterteilt, etwa in **Raumklima**, **Nachtlüftung**, **Zusatzsensoren** und **Fenster & Türen**. Ohne Fensterkontakt ist keine automatische Erkennung einer tatsächlich durchgeführten Lüftung möglich; Empfehlungen funktionieren trotzdem.

Bei einem Sensor an einer besonders kalten Wand- oder Fensteroberfläche kann der Assistent die Feuchte an dieser *gemessenen* Oberfläche zusätzlich bewerten. Ohne solchen Sensor wird keine Oberflächentemperatur geschätzt. Die Anzeige ist eine Beratungshilfe, keine Schimmeldiagnose.

### Motorisierte Fenster als Kontakt verwenden

Öffne die Einstellungen des Raums und wähle unter **Fenster & Türen** die Entität des Fensters aus. Du kannst einen Kontakt wie `binary_sensor.fenster` und ein Dachfenster wie `cover.dachfenster` zusammen verwenden. Home Assistant kann auch Rollläden und Markisen als `cover` führen. Wähle nur Entitäten aus, die tatsächlich die Öffnung eines Fensters melden. Der Assistent steuert die Geräte nicht.

Bei einem sich bewegenden Fenster gilt die gemeldete Position. Bei 0 % ist das Fenster geschlossen, oberhalb davon mindestens teilweise geöffnet. Ohne Position gilt während der Bewegung der letzte bestätigte Zustand. Fehlt er oder widersprechen sich Position und Zustand, bleibt die Lage unbekannt. Die Mindestdauer für eine bestätigte Lüftung bleibt bei fünf Minuten.

### Lüftung empfohlen für Automationen verwenden

Neue lokale Räume erhalten den Binärsensor ab v0.13.0 automatisch. Bei bestehenden Räumen behält Home Assistant die Einstellung bei. Falls der Sensor bisher deaktiviert war, kannst du ihn bei Bedarf einschalten.


1. Gehe zu **Einstellungen → Geräte & Dienste → Entitäten** und zeige auch deaktivierte Entitäten an.
2. Suche beim gewünschten lokalen Raum nach **Lüftung empfohlen** und aktiviere die Entität.
3. Verwende die von Home Assistant vergebene Entitäts-ID. Ein Beispiel ist `binary_sensor.badezimmer_lueftung_empfohlen`.

Der Sensor wird nur bei einer gültigen Empfehlung zum Öffnen oder Weiterlüften eingeschaltet. Eine Sicherheitssperre setzt ihn auf aus. Ohne verlässliche Bewertung ist er nicht verfügbar. Ein gelber Hinweis allein reicht nicht zum Einschalten. Die Einstellung der Kartenansicht ändert dieses Verhalten nicht.

**Der Binärsensor liefert eine Empfehlung. Er ersetzt keine vollständige Sicherheitssteuerung für motorisierte Fenster.** Eine eigene Automation muss auch mit einem nicht verfügbaren Sensor umgehen können.

## Standort und automatische Quellen

Standardmäßig wird der Standort von Home Assistant verwendet. Stattdessen kannst du eine feste `zone.*`-Entity oder einen mobilen `device_tracker.*` auswählen. Das ist insbesondere für mobile Installationen sinnvoll. Feste Zonen bleiben auch nach längerer Zeit ohne Zustandsmeldung gültig; eine Standort-Neuinitialisierung erfolgt nur bei relevanter Änderung der Zone.

**Bei mobilen Trackern:** Eine Positionsmeldung soll höchstens fünf Minuten alt sein. Eine bereits gültige Position kann bei einem kurzen Ausfall insgesamt bis zu 30 Minuten seit der letzten gültigen Meldung gehalten werden. Danach pausieren die automatischen standortgebundenen Quellen, statt unbemerkt auf den Heimstandort zu springen. Sofern `gps_accuracy` gemeldet wird, werden ungenaue Werte über 250 m nicht als neue verlässliche Position akzeptiert.

Die tatsächliche Abdeckung der Wetter- und Warnquellen findest du in [PROVIDER_COVERAGE.md](../PROVIDER_COVERAGE.md).

## Benachrichtigungen

Für Mitteilungen wird eine konfigurierte Home-Assistant-`notify`-Entity über `notify.send_message` verwendet. Du kannst schwere Wetter- und Außenluftgefahren melden lassen, wenn ein hinterlegter Kontakt tatsächlich offen ist. Optional sind vorsorgliche Hinweise sowie Meldungen wie „Lüften ist wieder sinnvoll“ oder „Lüften kann beendet werden“ möglich.

Die Anzeige einer roten Lüftungsempfehlung allein löst nicht automatisch eine Meldung aus. Lautstärke, Vibration und Zustellpriorität hängen vom gewählten Notify-Ziel ab.

## Bereits installierte Version aktualisieren

1. Erstelle ein **Home-Assistant-Backup**.
2. Aktualisiere die Integration über Marketplace oder HACS beziehungsweise ersetze die Integrationsdateien entsprechend deiner Installationsart.
3. **Entferne nicht erst die vorhandene Integration:** Dadurch könntest du bestehende Zuordnungen verlieren.
4. Starte Home Assistant neu.
5. Kontrolliere Räume, Sensorquellen, Dashboard-Karten und das Protokoll.

Falls HACS noch denselben Versionsstand anzeigt, prüfe, ob im Repository bereits ein tatsächlich neuer Release-Tag veröffentlicht wurde.

## Gut zu wissen

Im globalen Home-Assistant-Dialog für „Raum hinzufügen“ können unter Umständen auch Remote-Instanzen angeboten werden. Ein lokaler Raum lässt sich dort dennoch nicht an einen Remote-Hub anhängen; die Integration lehnt das ab. Verwende dafür einen lokalen Assistenten.

[← Zur Übersicht](../README.md)

## Benachrichtigung testen

Speichere zuerst ein Benachrichtigungsziel. Öffne anschließend die Konfiguration der lokalen Installation erneut. Wähle im Abschnitt Benachrichtigungen den Test aus und gehe weiter. Kontrolliere das angezeigte gespeicherte Ziel. Erst der Knopf zum Senden löst die Testnachricht aus. Zurück führt zum Formular mit deinem Entwurf. Die Rückmeldung bestätigt, ob Home Assistant den Auftrag akzeptiert hat. Den Empfang prüfst du am Zielgerät.

## Warum bleibt der Lüftungsbedarf bei 1.370 ppm bestehen?

Sobald der Raum 1.400 ppm erreicht hat, bleibt der hohe CO₂-bedingte Bedarf bis zum ersten Wert unter 1.350 ppm aktiv. Bei fallenden 1.370 ppm ist er also weiter aktiv. Bei steigenden 1.370 ppm ohne vorheriges Erreichen von 1.400 ppm bleibt er inaktiv. Der Messwert und seine fachliche Einordnung ändern sich dabei nicht. Andere Gründe, Mindestdauer und Sicherheitssperren entscheiden weiterhin mit.

Nach einer bestätigten Lüftung kann eine eigene Wiederanlaufgrenze gelten. Sobald die CO₂-Anforderung wieder aktiv ist, lässt ein Rückgang von 1.400 auf 1.399 ppm sie nicht erneut verschwinden.

## Wann braucht es eine zweite Messung?

Bei kleinen Rückbewegungen direkt an einer anderen Entscheidungsgrenze wartet die Empfehlung auf eine zweite, unabhängige Messung derselben Größe. Beispielsweise löst ein Windwert von 50 km/h die entsprechende Vorsicht sofort aus. Sinkt er auf 49,9 km/h, bestätigt erst eine weitere Messung auf der ruhigeren Seite die Rücknahme. Das erneute Auswerten eines gespeicherten Wetterwerts genügt dafür nicht. Größere Änderungen, Warnungen und bestätigte Fensterereignisse werden sofort ausgewertet. Aktuelle Messwerte bleiben sichtbar.
