# Ein Sprachpaket hinzufügen

Alle mitgelieferten Übersetzungen liegen in [custom_components/lueftungsberater/translations](../custom_components/lueftungsberater/translations). [en.json](../custom_components/lueftungsberater/translations/en.json) ist die Referenz für Schlüssel, Struktur und benannte Platzhalter.

1. Kopiere `en.json`. Benenne die Kopie nach dem Sprachcode aus dem Home-Assistant-Profil, beispielsweise `fr.json`. Für eine regionale Variante ist beispielsweise `fr-CA.json` möglich. Die eigene Textauflösung der Integration akzeptiert Groß-/Kleinschreibung und Unterstriche beim Vergleich.
2. Übersetze die Textwerte in **allen Bereichen**. `config` und `config_subentries` enthalten Formulare, Fehler, Abschnittsnamen und Hilfetexte. `selector` enthält Auswahleinträge. `entity` beschreibt Entitäten. Die flachen Einträge unter `common` enthalten Kartentexte, Empfehlungen, Begründungen, Dauerangaben, Nachtlüftung, Warnungserklärungen und Benachrichtigungen.
3. Behalte sämtliche Schlüssel und die Verschachtelung bei. So benötigt ein Feld innerhalb eines Abschnittes seine Beschriftung unter `sections.<Abschnitt>.data.<Feld>`. Bei Umstellungen im Satz dürfen benannte Platzhalter wandern. Aus `Room {index}` darf etwa `Pièce {index}` werden. Feldnamen in den Klammern, Maßeinheiten und technische Optionswerte müssen ihre Bedeutung behalten. Verwende reinen Text.
4. Prüfe aus dem Projektverzeichnis die Dateien mit den folgenden Befehlen. Der zweite Befehl prüft das aus Englisch erzeugte Startmodul für den Kartenpicker und die erste Darstellung. Nach Änderungen an englischen Kartentexten erzeugt `python tools/build_card_fallback.py` das Modul neu. Zusätzliche Sprachen brauchen nur die neue JSON-Datei.

```sh
python tools/validate_translations.py
python tools/build_card_fallback.py --check
python -m pytest -q tests/test_v0121_languages.py
node tests/frontend_v0121_profiles_test.mjs
```

5. Installiere die Übersetzung in einer Testinstanz, starte Home Assistant neu und lade das Dashboard erneut. Wähle die Sprache im persönlichen Profil und kontrolliere mindestens Einrichtungsdialog, Raumkarte, Historie und eine dynamische Begründung. Reiche die Sprachdatei zusammen mit den Prüfergebnissen als Pull Request ein.

## Wie die Auswahl funktioniert

Home Assistant übersetzt native Dialoge mit seinem eigenen Frontend. Die mitgelieferten Karten nehmen die aktive Sprache aus dem jeweiligen Browserprofil. Sie fragen die lokalen Texte beim angemeldeten HA-WebSocket ab. Die Integration löst jeden Schlüssel in der Reihenfolge **genaue Variante → Basissprache → Englisch** auf. Diese Auflösung erlaubt auch für einzelne fehlende oder fehlerhafte Laufzeittexte eine lesbare Anzeige. Die Entwicklungsprüfung verlangt für einzureichende Sprachpakete die vollständige englische Struktur.

Die Karten erhalten nur den für sie benötigten Ausschnitt. Im Backend werden installierte Pakete auf Anforderung im Executor geladen und anschließend wiederverwendet. Die Anzeige übersetzt die bereits berechneten Entscheidungsschlüssel. Zwei angemeldete Profile können denselben Raum gleichzeitig in verschiedenen Sprachen sehen.

## Gemeinsame Daten und Benachrichtigungen

Ein gespeicherter Raumname, eine umbenannte Entität, ihr Recorder-Verlauf und der serverseitige Zustandsdatensatz sind für alle Benutzer gemeinsam. Die Karten setzen aktuelle Empfehlung, Grund und Dauer mit der Sprache des Betrachters zusammen. Ein alter Remote-Peer kann einzelne Texte ausschließlich als fertigen Text liefern. In diesem Fall bleibt dessen Original sichtbar, soweit er zur gewählten Perspektive gehört. Für automatisch vergebene Registry-Namen und Formularvorschläge ohne bekannte Benutzeridentität dient die HA-Systemsprache als Grundlage. Die Sprache selbst benannter Geräte und Räume bestimmt der Eigentümer.

Mobile-App-Notify-Entitäten lassen sich über ihren Registrierungseintrag einem Benutzer zuordnen. Die Integration liest dessen gespeicherte Frontend-Sprachpräferenz. Bei HA-Benachrichtigungsgruppen mit verschiedenen ermittelbaren Sprachen werden die Ziele nach Sprache angesprochen. Bei gleicher Sprache wird die Gruppe wie eingerichtet aufgerufen. Bei einem unbekannten Empfänger oder fehlenden Profilwert gilt die HA-Systemsprache. Ein fehlendes Paket fällt auf Englisch zurück. Bei einem Fehler mit mehreren unterschiedlichsprachigen Liefergruppen kann Home Assistant einen neuen Zustellversuch benötigen. Bereits erfolgreich ausgelieferte Teilgruppen können dabei eine Wiederholung erhalten.

Amtliche Originalmeldungen, Handlungsempfehlungen der Behörde, Quellen und CAP-Sprachkennungen bleiben erhalten. Ein neues Oberflächensprachpaket erweitert die Fähigkeiten der fachlichen Warntextanalyse nicht.
