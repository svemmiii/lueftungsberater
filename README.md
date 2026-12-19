<p align="center">
  <img src="custom_components/lueftungsberater/brand/icon.png" alt="Lüftungsassistent" width="96">
</p>

# Lüftungsassistent

**Deutsch** · [English](README.en.md)

[![Community catalog](https://img.shields.io/badge/HACS-listed-41BDF5)](https://github.com/hacs/default/blob/master/integration)
[![GitHub release](https://img.shields.io/github/v/release/svemmiii/lueftungsberater?include_prereleases)](https://github.com/svemmiii/lueftungsberater/releases)
![Home Assistant 2026.6.0+](https://img.shields.io/badge/Home_Assistant-2026.6.0%2B-18BCF2)
[![License MIT](https://img.shields.io/github/license/svemmiii/lueftungsberater)](LICENSE)
![Alpha](https://img.shields.io/badge/Status-Alpha-orange)

**Wissen, wann Lüften sinnvoll ist – und wann das Fenster besser geschlossen bleibt.**

Lüftungsassistent ist eine Integration für **Home Assistant**. Sie verbindet die Messwerte deiner Räume mit Wetter, Außenluftqualität und amtlichen Warnungen und macht daraus verständliche Empfehlungen. Statt starrer Zeitpläne berücksichtigt sie, was gerade drinnen und draußen passiert.

> [!IMPORTANT]
> **Alpha-Version:** Das Projekt wird weiterentwickelt und ist noch nicht in jeder Geräte- und Warnquellenkombination getestet. Die Empfehlungen ersetzen weder amtliche Warnungen noch die eigene Einschätzung vor Ort.

**Voraussetzungen:** Home Assistant **2026.6.0 oder neuer** · Marketplace oder HACS für die empfohlene Installation · je Raum ein Temperatur- und ein Luftfeuchtesensor

## Auf einen Blick

| | Das bringt dir Lüftungsassistent |
| --- | --- |
| 🌡️ **Raumklima** | Empfehlungen anhand von Temperatur, relativer und absoluter Feuchte; optional CO₂, Luftschadstoffe und weitere Sensoren |
| 🌤️ **Außenbedingungen** | Wetter, Regen, Wind und Außenluftqualität – auf Wunsch automatisch passend zum Standort |
| 🛡️ **Sicherheit** | Amtliche Warnungen, nachvollziehbare Sperrgründe und vorsichtiger Umgang mit unklaren Daten |
| 🌙 **Nachtlüftung** | Ein zusätzlicher Ausblick, wann längeres Lüften in der Nacht sinnvoll sein könnte |
| 🪟 **Fensterkontakte** | Erkennt laufende Lüftungen, unterscheidet Mindestdauer von Erfolg und schützt die Raumampel vor reinen Fenster-Umschalt-Effekten |
| 📊 **Dashboard & Verlauf** | Kompakte Raumkarten, Mehrraumübersicht und eine optionale Historienkarte |
| 🏠 **Mehrere Installationen** | Mehrere lokale Instanzen und optionaler Zugriff auf ein zweites Home Assistant über Tailscale |

Die optionale Raumeinstellung **Passive Belüftung** sowie das lokale, begrenzte Raumlernen können eine dauerhaft gute Luftversorgung berücksichtigen, ohne eine vermutete Frischluftzufuhr als nachgewiesenes Fensterlüften zu behandeln. Die Luftaustauscherkennung ist zunächst im Beobachtungsmodus. Für die Unterdrückung einer reinen 24-Stunden-Routine werden auch CO₂-Schwankungen, Messlücken und die Aktualität des CO₂-Sensors geprüft. Die Einstellung verkürzt bei stabil guten Messwerten die erforderliche Beobachtungszeit, ersetzt aber keinen Messnachweis.

Du brauchst dafür keine komplette Sensorlandschaft: **Temperatur und Luftfeuchtigkeit innen genügen für den Einstieg.** CO₂, Fensterkontakte, zusätzliche Luftsensoren und eigene Außensensoren sind optional.

In der **Raumansicht** kann eine erfolglose Feuchtelüftung **Grün mit Schließempfehlung** ergeben, obwohl die Raumfeuchte noch erhöht ist. Das bedeutet nicht, dass die Feuchte behoben wäre. In der **Lüftungsampel** bedeutet Grün dagegen wie bisher, dass die Außenbedingungen zum Lüften günstig sind. Details stehen unter [laufender Lüftung und Fensterkontakten](docs/FUNKTIONEN.md#laufende-lüftung-und-fensterkontakte).

Motorisierte Dachfenster kannst du in den Raumeinstellungen ausdrücklich als **Fensterkontakt** auswählen. Entitäten der Domain `cover` lassen sich mit binären Kontakten kombinieren. Der Assistent liest Zustand und gegebenenfalls Position aus. Er fährt keine Fenster oder Rollläden.

## In wenigen Schritten starten

Der Lüftungsassistent ist im offiziellen HACS-Community-Katalog gelistet. Du musst das Repository nicht manuell hinzufügen.

1. Öffne ab Home Assistant **2026.11** den **Marketplace** unter **Einstellungen**. Mit **2026.6 bis 2026.10** öffnest du **HACS**.
2. Suche nach **Lüftungsassistent** oder öffne den [Katalogeintrag direkt in deinem Home Assistant](https://my.home-assistant.io/redirect/hacs_repository/?owner=svemmiii&repository=lueftungsberater&category=integration).
3. Installiere **Lüftungsassistent** und starte Home Assistant neu.
4. Öffne **Einstellungen → Geräte & Dienste → Integration hinzufügen** und wähle **Lüftungsassistent**.
5. Lass Wetter und Warnungen zunächst auf **Automatisch**, wenn du keine eigenen Quellen verwenden möchtest.
6. Lege deinen ersten Raum an und wähle Temperatur- und Feuchtesensor aus.
7. Füge im Dashboard die Karte **Lüftungsassistent – Raum** oder **Lüftungsassistent – Übersicht** hinzu.

Alles Weitere – von eigenen Warnquellen über Fensterkontakte bis zu Benachrichtigungen – lässt sich später ergänzen. Wenn bereits eine Installation vorhanden ist, **aktualisiere sie regulär über Marketplace oder HACS, statt sie zu löschen**. Vor einem Update empfiehlt sich ein Home-Assistant-Backup.

[**Einrichtung und Optionen im Detail →**](docs/EINRICHTUNG.md)

## Was zeigt die Empfehlung an?

Der Assistent wägt mehrere Gründe gemeinsam ab: Ist die Luft im Raum zu feucht? Hilft die Außenluft beim Abkühlen? Ist der CO₂-Wert hoch? Würden Regen, Wind oder schlechte Außenluft das Lüften gerade unvorteilhaft machen?

Beide Ansichten greifen auf dieselbe intelligente Entscheidung zurück, aber die **Farben bedeuten nicht dasselbe**:

| Ansicht | Grün | Orange/Rot |
| --- | --- | --- |
| **Raumluft-Ampel (`room_air`, Standard)** | Fenster schließen oder geschlossen lassen | Fensterlüftung empfohlen / dringend nötig |
| **Lüftungsampel (`ventilation`)** | Außenbedingungen sind zum Lüften günstig | Außenbedingungen sind ungünstig bis sehr ungünstig |

Gelb signalisiert in der Raumluft-Ampel einen Hinweis oder eine Lüftungsmöglichkeit, in der Lüftungsampel eingeschränkte Außenbedingungen. Fehlende Sensordaten bleiben in den Hinweisen gelb gekennzeichnet, auch wenn ein optionaler Fensterkontakt ausfällt. Beide Ansichten zeigen amtliche Sperren gesondert an.

Beide Darstellungen verwenden dieselbe Entscheidungslogik. Die Raumkarte erklärt zusätzlich, **warum** sie etwas empfiehlt. Eine echte Sicherheitssperre wird in Weiß mit einem **🔒** angezeigt und hat Vorrang vor normalen Lüftungsempfehlungen.

Wenn mehrere wichtige Gründe zur Empfehlung passen, wechselt die Raumkarte stündlich zwischen höchstens drei davon. Ist ein Wert wieder unauffällig oder fehlt er, kann die Karte einmal darauf hinweisen, dass er zuvor auffällig war. Bis zum Ende der laufenden Stunde bleibt dieser Hinweis auch bei weiteren Schwankungen stehen. Messwerte, Störungen, geänderte Fensterempfehlungen, Warnungen und Entwarnungen siehst du weiterhin sofort. Das Standortlernen erkennt auch ungewöhnlich niedrige Schadstoffwerte. Allein dadurch entsteht kein Lüftungsbedarf.

Für eigene Automationen kannst du beim jeweiligen lokalen Raum unter **Einstellungen → Geräte & Dienste → Entitäten** den standardmäßig deaktivierten Binärsensor **Lüftung empfohlen** aktivieren. Er ist bei einer konkreten Empfehlung zum Öffnen oder Weiterlüften an. Bei einer Sicherheitssperre ist er aus. Fehlt eine verlässliche Bewertung, ist er nicht verfügbar. **Der Sensor gibt eine Empfehlung und ersetzt keine vollständige Sicherheitssteuerung für motorisierte Fenster.**

[**Mehr zur Entscheidungslogik →**](docs/FUNKTIONEN.md)

## Amtliche Warnungen und Fenstersicherheit

Eine passende amtliche Warnung mit **eindeutig angekündigten Böen ab 90 km/h** kann das Lüften bereits **30 Minuten vor dem erwarteten Beginn** sperren. Auch eine ausdrücklich geltende amtliche Anweisung zum Schließen von Fenstern oder zum Vermeiden von Außenluft kann eine Sperre auslösen. Standort, Gültigkeitszeit und Einschränkungen werden dabei berücksichtigt.

**Wichtig:** Starke *gemessene* Windböen ohne passende amtliche Meldung beeinflussen die normale Wetterbewertung, erzeugen aber nicht automatisch denselben amtlichen Hardlock. Eine Warnfarbe allein bedeutet ebenfalls noch keine absolute Fenstersperre. Bei fehlender Warnabdeckung wird keine Entwarnung vorgetäuscht.

Jede angezeigte amtliche Warnung macht kenntlich, ob sie eine Sicherheitssperre auslöst, erst später auslösen kann, keine Sperre verursacht oder nicht eindeutig bewertet werden kann. Rein informative Warnungen werden bei aktivierter entsprechender Einstellung angezeigt.

Automatische amtliche Quellen hängen vom Land ab: In Deutschland ist unter anderem NINA eingebunden, in weiteren unterstützten Regionen nationale Dienste oder Wetterwarnungen über CAP/MeteoAlarm bzw. NWS. Welche Warnarten tatsächlich abgedeckt sind, wird kenntlich gemacht.

[**Warnungen, Hardlocks und Quellen genau erklärt →**](docs/WARNUNGEN.md) · [**Abdeckung der Anbieter →**](PROVIDER_COVERAGE.md)

## Karten und Verlauf

<p align="center">
  <a href="docs/images/room.png"><img src="docs/images/room.png" width="348" alt="Raumkarte mit Lüftungsempfehlung, Begründung und Innen- und Außenmesswerten"></a>
  <a href="docs/images/history.png"><img src="docs/images/history.png" width="348" alt="Historienkarte mit Messwertverlauf, Raumstatus und Einzelwerten"></a>
</p>
<p align="center"><em>Raumkarte und Historienkarte</em></p>

<p align="center">
  <a href="docs/images/locations.png"><img src="docs/images/locations.png" width="430" alt="Standortübersicht Locations mit Home und Motorhome"></a>
</p>
<p align="center"><em>Übersicht mehrerer Standorte und Räume</em></p>

- **Raumkarte:** Zeigt Empfehlung und Status im kompakten Modus. Das Fenstersymbol rechts zeigt den Kontaktzustand und klappt bei einem Tipp die Details auf oder zu. Ein gelbes Fragezeichen bedeutet unbekannt, ein neutrales steht für einen Raum ohne Fensterkontakt. Nachtlüftungshinweise und aktive Sperren bleiben sichtbar. Im visuellen Editor lässt sich die Hintergrund-Deckkraft optional auf 0–100 % einstellen; ohne Änderung bleibt dein Theme erhalten.
- **Übersicht:** Fasst mehrere Räume zusammen; die Detailkarte öffnet sich erst beim Antippen.
- **Historienkarte:** Zeigt vorhandene Messwertverläufe. Optional können zusätzliche Historien ab der Aktivierung aufgezeichnet werden – frühere Werte werden nicht nachträglich erfunden.

[**Dashboard-Karten →**](docs/DASHBOARD.md) · [**Historienkarte einrichten →**](docs/HISTORIE.md)

In der Historie wählst du einen Zeitpunkt direkt im Graphen mit Maus oder Finger. Der Pfeil unter dem Graphen merkt sich, ob du die Einzelwerte im Alltag sehen möchtest. Am rechten Rand oder nach fünf Minuten ohne Interaktion kehrt die Karte zur Liveansicht zurück.

## Sprachen, Daten und Datenschutz

Die Länderkarte und die 402 [Kreiswarngebiete des Deutschen Wetterdienstes](custom_components/lueftungsberater/assets/SOURCES.md) sind im Paket enthalten. NINA kann damit Teilgebiete einer deutschen Warnung schon beim ersten Start unterscheiden. Erst bei der ersten Nutzung von MeteoAlarm lädt Home Assistant einmalig zwei [geprüfte Originaldateien](custom_components/lueftungsberater/assets/SOURCES.md) mit zusammen rund 31,5 MB im Hintergrund. Hierfür werden keine Koordinaten mitgeschickt. Deutschland mit NINA allein und reine Remote-Empfänger benötigen diesen Download nicht. Vorhandene Installationen behalten ihre Einstellungen. Ein Neustart oder Ortswechsel lädt denselben gültigen Datenstand nicht erneut. [Details zu Aktualisierung und Ausfällen](docs/GEODATEN.md).

Die Benutzeroberfläche und die eigenen Empfehlungen stehen auf **Deutsch, Englisch und Türkisch** zur Verfügung. Amtliche Originaltexte werden nicht automatisch übersetzt. Die Auswertung strukturierter Warnfelder ist von der Oberflächensprache getrennt; bei Freitexten hängt die Erkennung weiterhin von den unterstützten Sprachmodulen und Formulierungen ab.

Eigene Außensensoren haben Vorrang. Fällt ein automatischer Außenluftwert aus, bleiben andere gültige Messwerte nutzbar. Fehlende Werte werden nicht erfunden. Die Integrationsdiagnostik zeigt unter anderem Datenalter, Quellenwechsel und den Stand des CO₂-Modelllaufs.

Ohne Tailscale-Remote bleiben deine Raum- und Home-Assistant-Sensordaten lokal. Für automatische Wetter-, Luftqualitäts- und Warnquellen werden externe Dienste mit den für den jeweiligen Abruf benötigten Standortangaben abgefragt. Eine eingerichtete Tailscale-Verbindung überträgt aktuelle, freigegebene Raum-Snapshots, aber keine vollständige Recorder-Historie.

[**Tailscale-Remote →**](docs/REMOTE.md)

## Dokumentation

| Thema | Beschreibung |
| --- | --- |
| [Einrichtung](docs/EINRICHTUNG.md) | Installation, Sensoren, Einstellungen, mobile Standorte und Benachrichtigungen |
| [Funktionen](docs/FUNKTIONEN.md) | Raumklima, Wetter, Nachtlüftung, Sitzungen und Datenqualität |
| [Warnungen](docs/WARNUNGEN.md) | Sicherheitsregeln, amtliche Quellen, Grenzen und mehrsprachiges CAP |
| [Dashboard](docs/DASHBOARD.md) | Raumkarte, Übersicht und Anzeigeoptionen |
| [Historie](docs/HISTORIE.md) | Historienkarte, Beispielkonfiguration, Recorder und Aufbewahrung |
| [Tailscale-Remote](docs/REMOTE.md) | Einrichtung, Berechtigungen, Datenschutz und Fehlerfälle |
| [Häufige Fragen](docs/FEHLERBEHEBUNG.md) | Typische Probleme und Hinweise zur Fehlermeldung |
| [Übersetzen](docs/UEBERSETZEN.md) | Sprachdateien, Profilsprache und Benachrichtigungen |
| [Entwicklungsbericht v0.12.3 Alpha](docs/ENTWICKLUNGSBERICHT-v0.12.3.md) | Begründungen, Fensterkontakte, Binärsensor, Geodaten, Laufzeiten und Grenzen |
| [Entwicklungsbericht v0.12.2](docs/ENTWICKLUNGSBERICHT-v0.12.2.md) | Änderungen, Datenquellenrecherche, Tests, Messungen und Dateiliste |
| [Änderungen](CHANGELOG.md) | Änderungen pro Version, einschließlich v0.12.3 |

## Probleme melden und mithelfen

Etwas funktioniert nicht wie erwartet? Bitte öffne ein [GitHub-Issue](https://github.com/svemmiii/lueftungsberater/issues) und nenne nach Möglichkeit deine Home-Assistant-Version, die Version des Lüftungsassistenten, betroffene Sensoren und die entsprechenden Protokollmeldungen. **Bitte keine Zugangstoken, Standortkoordinaten oder anderen privaten Daten veröffentlichen.**

Die Integration ist als **Alpha** gekennzeichnet. Nicht jeder Wetterdienst und nicht jedes Land besitzt eine vollständige amtliche Warnabdeckung.

**Lizenz:** [MIT](LICENSE) · **Releases:** [GitHub](https://github.com/svemmiii/lueftungsberater/releases)
