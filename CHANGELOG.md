# Änderungen

## v0.12.3 – Alpha

- Der optionale Sensor „Lüftung“ zeigt wieder den Fensterzustand. Für die CO₂-Mindestlüftung zählt nur bestätigte Öffnungszeit. Nach einem Neustart wechselt eine laufende Sitzung nicht auf einen anderen Kontakt.
- Verspätete GPS-Meldungen verdrängen keinen neueren Standort. Die Haltefrist läuft ab der ursprünglichen Messung.
- Der Assistent prüft Warnungen und Entwarnungen anhand ihrer Identität und Wirksamkeit. Fehlerhafte Details blockieren den nächsten regulären Versuch nicht. Nach einem geprüften Wechsel der Geodaten wertet er vorhandene Meldungen lokal neu aus.
- Schmale Karten lassen mehr Platz für Text und Fenstersymbole. Offene Dialoge prüfen die Remote-Freigabe erneut. Lokaler Regenkontakt, aktuelle Bewertung und Vorhersage zeigen jeweils die passende Quelle.

- NINA löst deutsche Kreiswarngebiete vom ersten Start an lokal auf. Ein unvollständiger Feed kann eine bestätigte Schließanweisung nicht allein durch eine Lücke aufheben.
- Im Wohnmobil bleiben Warnungen bei unverändertem GPS-Punkt während der Haltefrist verfügbar. Der Kreis wird für jeden übernommenen Punkt präzise geprüft.
- Der Assistent folgt der ausgewählten Fensteridentität. Unbeobachtete Zeit bei Unterbrechungen verlängert die Lüftungsdauer nicht mehr.
- Remote-Karten ziehen alte Anweisungen bei einem Ausfall zurück. Konfigurierte Außenmesswerte bleiben sichtbar und das Regenfeld kann den aktuellen Zustand zeigen.

- Eine defekte Teilfläche kann einen gültigen Standorttreffer in einer anderen Teilfläche nicht mehr verdecken. Ohne bestätigten Treffer bleibt ein unvollständig prüfbares Gebiet ungeklärt.
- Die Warnungsverarbeitung prüft alle Angaben zur Wahl zwischen Polygon und Gebietskennung. Bei Widersprüchen trifft sie keine willkürliche Auswahl. Sie erkennt auch selbstschneidende Polygone mit einer rechnerischen Fläche ungleich null.

- Die Ländererkennung funktioniert ohne Internet. Bei aktiver MeteoAlarm-Nutzung wird die geprüfte Ausgabe vom 13.11.2026 mit 2.019 Warngebieten und 1.811 Zuordnungen einmalig vom offiziellen Projekt geladen. Die lokale Datenbank bleibt außerhalb des HACS-Verzeichnisses erhalten. Es gibt keine neuen Einstellungen.
- Unklare Gebiete bleiben als technische Unsicherheit sichtbar. Die 71 früher ins Leere führenden Verweise bleiben ungeklärt. Der [Entwicklungsbericht](docs/ENTWICKLUNGSBERICHT-v0.12.3.md) beschreibt die Korrekturen gegenüber RECHECK.

- Fensterereignisse werden mit ihrer tatsächlichen Zeit verarbeitet. Schließt das letzte Fenster nach 4 Minuten und 59 Sekunden, bleibt die Lüftung auch bei verspäteter Verarbeitung abgebrochen. Eine echte Schließlücke trennt zwei Sitzungen.
- Das Fenstersymbol rechts auf der Raumkarte zeigt den Kontaktzustand und schaltet die Details um. Die gespeicherte Ansicht bleibt im Browserprofil erhalten.
- Technische Hinweise sind auch in Begründungen, Warnungszusätzen und der Historie gelb und punktiert unterstrichen. Amtliche Originaltexte behalten ihr bisheriges Aussehen.
- Freigegebene Remote-Räume melden konfigurierte Messfelder ohne lokale Quell-IDs. Bei einem fehlgeschlagenen Abruf zeigt die Karte keinen alten Fensterzustand als bestätigt an.

- Der Mindestabstand regulärer HTTP-Abrufe gilt auch dann, wenn Hintergrundaufgaben verspätet starten. Dringende Warnungen, die erste Datenabfrage und die bestehenden Fristen behalten ihre Ausnahmen.
- Die Raumbewertung prüft unveränderte Messreihen und Lüftungsgründe seltener mehrfach. Neue Messwerte, Zeitabläufe und Warnungen bleiben sofort wirksam. Vorhandene Speicherstände bleiben lesbar.
- Die Paketprüfung erlaubt die Länderkarte von Natural Earth und die DWD-Kreiswarngebiete. Die beiden früheren GZIP-Sammlungen und die vollständigen Warngebietsverzeichnisse sind aus dem Archiv entfernt.
- Das Standortlernen erkennt bei jedem Schadstoff auch ungewöhnlich niedrige Messwerte. Für einen Hinweis auf günstige Außenluft bleiben die absolute Belastung und die vorhandenen Schutzregeln maßgeblich.
- Die Raumkarte zeigt im stündlichen Wechsel bis zu drei relevante Gründe. Neue Fensterempfehlungen, Sperren, Warnungen und Entwarnungen werden sofort berücksichtigt. Die Quelle bestimmt die Begründung auch für entfernte Räume.
- Schwankende oder fehlende Messwerte lassen den Begründungstext nicht mehr hin und her springen. Entfällt ein Grund, kann die Karte einmal zu einem neutralen Hinweis wechseln. Der ursprüngliche Stundenwechsel bleibt erhalten. Das gilt auch für die Standardtexte.
- Motorisierte Dachfenster und andere manuell gewählte `cover`-Entitäten lassen sich zusammen mit binären Fensterkontakten auswerten. Es gibt keine automatische Ansteuerung.
- Der optionale Binärsensor **Lüftung empfohlen** gibt pro lokalem Raum die abschließende Empfehlung der Raumluft-Ampel aus. Er ist standardmäßig deaktiviert.
- Technische Ausfälle und weiterverwendete Daten sind in den Karten einheitlich gekennzeichnet.
- Zwei Ruff-F402-Befunde bei Warnungsreferenzen und eine doppelte Wetterwiederholung bei verzögerten Antworten wurden behoben. Der Test für diese Situation berücksichtigt die simulierte Wartezeit von Home Assistant.

Vielen Dank an @shennig84 für den Vorschlag, Cover als Fensterkontakte zu unterstützen ([#1](https://github.com/svemmiii/lueftungsberater/issues/1)).

[Entwicklungsbericht](docs/ENTWICKLUNGSBERICHT-v0.12.3.md) · [English release notes](docs/RELEASE-NOTES-v0.12.3.md)

## v0.12.2

- Fehlende, unplausible und abgelaufene CAMS-Werte werden einzeln erkannt. Gültige Messgrößen und ihre originalen Zeitstempel bleiben bei Teilausfällen nutzbar. Für eine zusammenhängende Teillücke gibt es höchstens einen zusätzlichen gebündelten Abruf.
- Die Diagnose zeigt Quelle und Alter des verwendeten Außen-CO₂-Werts, die letzte Antwort pro Modellgröße sowie Modelllauf und Vorhersagehorizont. Ein eigener Außenfühler erhält bei seiner Rückkehr wieder Vorrang. Die Karte ordnet auch den Ersatzwert der tatsächlich verwendeten Quelle zu.
- Eine verwaiste Warnquellen-Zuordnung blockiert im Automatikmodus keine Namensänderung mehr. Manuell oder kombiniert konfigurierte Quellen lassen sich gezielt ersetzen. Das Einrichtungsformular und Benachrichtigungen vertragen einen fehlenden Profilsprachspeicher.
- Die Historienkarte kehrt nach fünf Minuten direkt zur Live-Anzeige zurück. Auch bei fokussierter Zeitraumwahl reagiert der anschließende Klick auf die Einzelwerte.
- Deutsche und englische README mit echten Dashboard-Beispielen, direktem Kataloglink und Installation über Marketplace oder HACS.

Hier stehen die **zusammengefassten Änderungen pro Version**, nicht einzelne interne Testläufe oder unfertige Zwischenstände. Für ältere tatsächlich veröffentlichte Fassungen ist die [GitHub-Releaseübersicht](https://github.com/svemmiii/lueftungsberater/releases) die maßgebliche Quelle.

## v0.12.1 – Stand zur Prüfung · 29. November 2026

- Die NINA-Gebietsauflösung, Polygonprüfung und CAP-Auswertung laufen im Executor. Die Geodatenbank schließt ihre Leseverbindungen nach jeder Abfrage. Der Warnungsumfang, die Abrufintervalle und die Grenzwerte bleiben erhalten.
- Die Konfigurationsmigration auf 1.16 räumt frühere Stations-Subentries, zugehörige Sensoren sowie eindeutig identifizierte Geräte auf. Zugeordnete Fremdgeräte und aktive Räume bleiben erhalten. Der Warnungscode verwendet reguläre Paketimporte.
- Die HTTP-Polling-Zähler stehen im Diagnoseexport des Eintrags. Bei gleichbleibender Raumempfehlung erzeugen geänderte Zähler keine zusätzlichen Recorder-Zustände.
- Die Historienkarte zeichnet den gewählten Zeitraum nach Eintreffen der Daten. Hover, Klick oder Touch wählen einen historischen Zeitpunkt. Am rechten Rand oder nach fünf Minuten ohne Bedienung verschwindet der Cursor. Historische Einzelwerte öffnen sich vorübergehend. Die manuelle Auswahl wird pro Browser, Kartenposition und Raum gespeichert.
- Die Übersetzungen für Deutsch, Englisch und Türkisch liegen im bestehenden Sprachordner. Weitere Oberflächensprachen können per JSON ergänzt werden. Abschnitts- und Feldpfade für passive Belüftung und weitere Warnhinweise wurden korrigiert. Zuordenbare Notify-Ziele unterstützen die Profilsprache.
- Der Karteneditor bezeichnet die Darstellungsgrößen als Klein, Mittel und Groß. Die manuelle Hintergrunddeckkraft wirkt direkt in der Vorschau. Bestehende YAML-Werte bleiben gültig.
- Jede angezeigte amtliche Meldung erhält ihre eigene Einordnung der Fenstersperre. Eine belegte aktive oder bevorstehende Sperre und unklare Fälle sind auch bei mehreren Meldungen unterscheidbar.

- Nachprüfung: Der Historiencursor und seine Einzelwerte kehren auch bei fokussiertem Zeitraumfeld zu Live zurück, ohne das Feld zu ersetzen. Nachtlüftungszeiten folgen der Anzeigezeitzone des Profils; die fachliche Nachtberechnung bleibt an der Quelle. Die Hintergrundfläche übernimmt den nativen Kartenhintergrund einschließlich Transparenz und Farbverlauf. Reine Informationsmeldungen verdecken keine gültige Entwarnung mehr; aktive oder nicht eindeutig rein informative Meldungen unterdrücken weiterhin widersprüchliche Entwarnungen.

[Prüfergebnisse und Migration](docs/ENTWICKLUNGSBERICHT-v0.12.1.md)

## v0.12.0 – Alpha (5. November 2026)

- GitHub-CI-Nachprüfung: Ruff-F401 in einem reinen Testmodul korrigiert; Übersetzungs- und Lifetime-Regressionsprüfungen auf die bereits geltende Fenster-Handlungsampel abgestimmt. Der CO₂-Lifetime-Test prüft ausdrücklich, dass anhaltender CO₂-Bedarf nicht wegen einer erfolglosen Feuchtesitzung als Grün erscheint. Keine Änderung an der Produktlogik.

- Anzeige-Randfälle: Ein eingerichteter, aber zeitweise ausgefallener Fensterkontakt erhält auch in der klassischen und individuell gestalteten Detailansicht einen gelben Hinweis. Insbesondere behauptet das Feld „Zuletzt gelüftet“ während `grace`, `unknown` oder `unavailable` keine weiterhin bestätigte Fensteröffnung. Der letzte bekannte Zustand wird intern nicht verändert; der Raum bewertet verfügbare Messwerte weiter. `unknown` und `unavailable` verändern nicht allein die Hauptampel.
- Ältere Remote-Snapshots der zwischenzeitlichen v0.12.0 mit vereinheitlichten Farben verwenden in der Lüftungsperspektive wieder den ursprünglichen nativen Empfehlungstext. Die damals gespeicherte, raumbezogene Begründung wird dort nicht zusätzlich angezeigt, wenn ihre Herkunft nicht zur Lüftungsperspektive passt; offizielle Sicherheitshinweise bleiben sichtbar. Aktuelle Remote-Versionen bleiben unverändert.

### Perspektivengetrennte Raum-Handlungsampel und Lüftungseignung (05.11.2026)
- **Grün heißt Fenster schließen oder geschlossen lassen**, auch wenn Innenwerte noch erhöht sind und weiteres Lüften wegen Außenluft oder fehlendem Fortschritt nicht sinnvoll ist. Gelb/Orange/Rot fordern niemals gleichzeitig zum Schließen auf; die interne Lüftungseignung bleibt als Diagnose erhalten.
- **Zwei Perspektiven bleiben getrennt:** `room_air` zeigt die sinnvolle Fensteraktion; `ventilation` bewertet die Eignung der Außenbedingungen (Grün bedeutet dort weiterhin zum Lüften geeignet). Raumkarte, Übersicht und Remote-Daten berücksichtigen den gewählten Modus.
- Bestehende Sensorattribute `ventilation_status` und `ventilation_recommendation_key` behalten ihre native Bedeutung. Der historische Entscheidungssensor speichert weiterhin die beim jeweiligen Modus gewählte Empfehlung; alte Recorder-Farben werden nicht nachträglich als neue Handlungsfarben ausgelegt. Der native Hauptsensorzustand für Automationen bleibt unverändert.
- Ein zeitweise nicht verfügbarer optionaler Fensterkontakt erscheint weiterhin als gelber Hinweis, überschreibt aber keine anhand der übrigen Sensoren ermittelte Raum-Handlungsfarbe.
- Fünf-Minuten-Schutz und 15-%-Ausnahme bleiben erhalten; wetterbedingte Schließentscheidungen werden auch während der Mindestzeit sichtbar. **Grün darf keinen Lüftungserfolg vortäuschen:** Die Erfolgsbestätigung prüft Sitzungs- und Messwerte separat.
- Historische Tests und aktualisierte Handlungsinvarianten für Engine, Transport, Lifetime-Tests und Frontend ergänzt.

### CI-Korrekturen (GitHub Actions, 05.11.2026)
- Veralteten DWD-Retry-Test auf höchstens einen Versuch pro Station und Abruf sowie Wiederaufnahme im nächsten Abruf angepasst.
- Unvollständige Lifecycle-/Speicher-Test-Attrappen um die bereits vorhandenen Zustandsfelder und den Ablauf-Timer ergänzt.
- Manifest um die gültige HACS-Kategorie `climate.fans_ventilation` ergänzt.


### Verlässlichere Fenster- und Feuchtebewertung

- Ein Fensterkontaktwechsel allein lässt die Raumampel nicht zwischen Grün und Nicht-Grün springen. Tatsächliche Messwertverschlechterungen und Sicherheitswarnungen können die Anzeige jederzeit verschärfen.
- Fünf Minuten Öffnungsdauer sind eine Mindestzeit, **kein Erfolgsnachweis**. Kürzere Lüftungen werden als Abbruch behandelt; ausschließlich bei mindestens 15 % Sicherheitsreserve innerhalb aller relevanten Gutbereiche kann eine vorzeitige Grünfreigabe erfolgen.
- Feuchtelüftungen behalten ungelösten Bedarf nach Abbruch, nach mindestens fünf Minuten ohne Verbesserung und nach wirkungslosen Langzeitversuchen. Die nun **grüne Handlungsampel** bei einer Schließempfehlung bedeutet trotzdem keinen behobenen Feuchtewert und keinen nachgewiesenen Lüftungserfolg.
- Bestätigte, erfolgreiche und abgebrochene Sitzungen werden getrennt geführt. Anzeige- und Sitzungszustände bleiben bei regelmäßigen Aktualisierungen und Neustarts konsistent.
- Begründungstexte erklären die aktuellen Lüftungsgründe und die sinnvollste Fensteraktion, ohne störende Zehntelminuten-Angaben; Deutsch, Englisch und Türkisch bleiben unterstützt.

### Individuelle Luftbeobachtung

- Optionale Raumeinstellung für **passive Belüftung** sowie begrenzte Beobachtung von CO₂-, Feuchte-, Temperatur- und verfügbaren Luftqualitätswerten; sie funktioniert auch ohne CO₂-Sensor mit eingeschränkter Aussagekraft.
- Ohne Fensterkontakt wird möglicher Luftaustausch nur **vermutet**, nicht als bestätigte Fensterlüftung gespeichert. Veraltete Vermutungen verschwinden nach 60 Minuten auch ohne weitere Sensoränderung.
- Die 24-Stunden-Routine kann bei nachweislich stabil guter Luft zurücktreten; große CO₂-Schwankungen, Messlücken und eigenständige Feuchte-, Schimmel- oder Schadstoffgründe bleiben relevant.

### Ressourcen, Datenquellen und Sicherheit

- Länder- und Warnregionsgeometrien werden über eine indexierte SQLite-Datenbank bedarfsgerecht geladen. Der bisherige vollständige JSON-RAM-Aufbau entfällt; Warnregions- und Länderdaten bleiben enthalten.
- Die 15-Minuten-Feuchtespitzenhistorie ist auf **180 Messwerte pro Raum** begrenzt. Bei sehr schnellen Sensorupdates werden Originalwerte und Zeitstempel nach schmalen Feuchtebereichen zusammengefasst. Die maximale Abweichung des gleitenden Minimums beträgt für gültige 0–100 % unter **0,625 Prozentpunkten**; Grenzfälle unmittelbar an der Sechs-Punkte-Spitzenschwelle können verzögert reagieren.
- Die bestehende gemeinsame, zeitversetzte Außenabfrageplanung bleibt erhalten. **DWD- und UBA-Stationskandidaten werden innerhalb eines Abrufs höchstens einmal angefragt.** Geeignete Ersatzstationen werden weiter geprüft; fehlende Messgrößen dürfen weiterhin aus dem bestehenden Modell-Fallback stammen.
- Doppelte Snapshot-Berechnungen und unnötige Messverlaufs-Schreibvorgänge wurden vermindert. Strukturierte amtliche Warnungen und ihre Sicherheitssperren bleiben vorrangig.

### Dashboard und Remote-Übersicht

- Die Raumkarte erlaubt eine individuell einstellbare Hintergrunddeckkraft von **0–100 %**; ohne Einstellung gilt weiterhin das aktive Theme. Texte und Ampelfarben werden nicht mit transparent.
- Die Gesamtansicht und ihr visueller Editor laden Remote-Gruppen beim Aufruf. **Ohne eingerichtete Remote-Instanzen läuft anschließend kein 30-Sekunden-Remote-Polling mehr.** Ein Home-Assistant-Konfigurationsereignis erkennt nachträglich hinzugefügte Verbindungen. Bei vorhandenen Remote-Instanzen werden die bestehenden 30-Sekunden-Aktualisierungen beibehalten; bei Entfernung und beim Abbau der Karte werden Timer und Abonnements freigegeben.

### Qualitätsstatus

- Ergänzte Regressionstests für Sitzungs- und Ampelfarben, Feuchte-Spitzen, Stationsausfälle und Remote-Gesamtansichten sowie bestehende Frontend- und Geodaten-Gegenproben.
- **Alpha / Pre-release:** Nach der Änderung der Handlungsampel stehen ein neuer vollständiger GitHub-Validate-Lauf und Update-/UI-Smoke-Tests auf einer echten HA-Instanz aus. Vor dem Update ein vollständiges Backup erstellen.

## v0.11.10

### Standort und Verfügbarkeit

- Feste Home-Assistant-Zonen wie `zone.home` werden bei unveränderten Koordinaten nicht mehr nach fünf Minuten fälschlich als neuer Standort gewertet. Geänderte Koordinaten oder relevante Höhenänderungen lösen weiterhin einen Standortwechsel aus.
- Normale Aktualisierungen behalten bereits verfügbare Wetter-, Prognose- und Warnungsdaten bis zur jeweils vorgesehenen Gültigkeitsgrenze. Ein unnötiger Neustart der automatischen Datenquellen entfällt.
- Bei tatsächlichen Standortwechseln oder nicht mehr gültigen mobilen Positionen werden ortsgebundene Daten weiterhin von neuen Warngebieten getrennt. Ein Ausfall wird nicht als Entwarnung behandelt.

### Luftqualität und Anbieterformate

- Die langfristige lokale Luftqualitäts-Basislinie orientiert sich am tatsächlich akzeptierten Außenstandort statt an einer eventuell abweichenden Wetter-Entity. Die bestehende Speicherung und bereits gelernte Werte bleiben erhalten; neue Standorte verwenden getrennte Ortsbereiche.
- Der Parser für UBA-Schadstoff-Metadaten akzeptiert zusätzlich indizierte JSON-Objekte und Einträge ohne wiederholte Komponenten-ID. Unbekannte Metadaten werden weiterhin nicht als Messwerte interpretiert.
- Regressionstests für unbewegte Zonen, echte Standortänderungen, mobile Positionen, Luftqualitäts-Ortsbindung und UBA-Metadaten ergänzt.

**Hinweis:** Die Änderungen wurden mit gezielten isolierten Tests und Syntaxprüfungen überprüft. Ein vollständiger Home-Assistant-Integrationstest mit echten Anbieterantworten bleibt für die Alpha-Version erforderlich.

## v0.11.9

### Automatische Datenquellen und weniger unnötige Abrufe

- Gemeinsame, verteilte HTTP-Abrufe für Wetter, Luftqualität und Warnungen mit begrenzter Parallelität.
- Standortbezogene Stationsauswahl: verfügbare, frische DWD- und UBA-Messwerte werden je Messgröße bevorzugt; fehlende Daten können aus geeigneten Modellen ergänzt werden.
- Dringliche Warnungsabrufe werden bei freier Kapazität bevorzugt, ohne das übrige Abrufsystem grundsätzlich zu umgehen.

### Amtliche Warnungen und Sicherheit

- Mehrsprachige CAP-Informationsblöcke bleiben mit ihren eigenen Zeit-, Gebiets- und Herkunftsangaben erhalten.
- Strukturierte Böenwerte unterstützter Anbieter werden unabhängig davon geprüft, ob der begleitende Freitext sprachlich erkannt wird.
- Für eindeutig zugeordnete amtliche Böen ab **90 km/h** kann eine Fenstersperre **30 Minuten vor dem erwarteten Beginn** greifen.
- Angaben zu Einheiten, strikt offenen Geschwindigkeitsgrenzen, Orten, Höhen und einzelnen Zeitfenstern werden differenzierter behandelt; verneinte oder widersprüchliche Aussagen werden nicht einfach gleichgesetzt.
- Die Warntextverarbeitung besitzt getrennte Spracheinstiege für Deutsch, Englisch und Türkisch; weitere unterstützte Textsprachen werden separat verwaltet.
- Bestätigte Schutzsperren werden bei bloßen Provider-Ausfällen nicht automatisch als entwarnt behandelt.

### Home Assistant und Darstellung

- Zeitzonenauflösung in asynchronen Abläufen so angepasst, dass neue Zeitzonen nicht direkt auf dem Event-Loop-Thread von der Festplatte geladen werden müssen.
- Vorhandene Raumkonfigurationen und Sensorzuordnungen werden bei einem normalen Update weiterverwendet; die Oberfläche und der HTTP-Planer bleiben in ihren bisherigen Aufgabenbereichen erhalten.
- Zusätzliche Regressionstests für Warnungen, Zeitangaben und die Zusammenarbeit mit der Sicherheitslogik.

### Wichtige Grenzen

- Es handelt sich weiterhin um eine **Alpha-Version**. Nicht jeder Standort besitzt automatische amtliche Warnabdeckung.
- Sehr starke **gemessene** Böen ohne passende amtliche Warnung sind nicht automatisch derselbe Hardlock wie eine amtliche Windwarnung.
- Für ein produktives Update empfiehlt sich ein Home-Assistant-Backup.

Ausführliche aktuelle Bedien- und Sicherheitshinweise stehen unter [Dokumentation](README.md#dokumentation).

---

**Frühere Veröffentlichungen:** [GitHub Releases](https://github.com/svemmiii/lueftungsberater/releases). Die früheren, nicht veröffentlichten internen Testzwischenstände werden hier bewusst nicht als eigene Versionen aufgeführt.
