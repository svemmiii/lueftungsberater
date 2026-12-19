# Sichtprüfung der Datenhinweise · v0.12.3 Alpha

Chromium 158.0.8127.0 hat in der zusätzlichen Prüfserie 2.292 sichtbare Texte und Links geprüft. Die Tabelle fasst identische Auslöser zusammen. Jede Zeile wurde in allen drei Sprachprofilen im hellen und dunklen Theme geprüft.

Für jeden Eintrag prüft das Skript die Sichtbarkeit im Layout, die berechnete Schriftfarbe, die Unterstreichung, ihre Farbe und den Stil `dotted`. Im hellen Theme gilt der Rückfallwert `#f9c74f`, im dunklen die benutzerdefinierte Warnfarbe `#ffd700`.

Die Kennungen stammen aus den Tests. `missing` bezeichnet einen konfigurierten Wert ohne aktuelle Messung. `hidden` prüft den Hinweis bei ausgeblendetem Feld. Die Gruppierung richtet sich nach der Ausgangsansicht. Bei individueller Feldauswahl der Standardkarte greift das klassische Layout. Die Einträge zur Historie prüfen auch die Ausgabe einzelner übersetzter Registrierungs- und Recorder-Fehler mit vorgegebenen Meldungen.

| Auslöser oder Schlüssel | Ansicht | Sprachprofile | Prüfungen | Ergebnis |
| --- | --- | --- | ---: | --- |
| `absolute_in missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `absolute_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `area_verified=false` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `cached=true` | Remote-Popup | DE, EN, TR | 6 | Bestanden |
| `co2_grace` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `co2_grace hidden` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `co2_measurement_timeout` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `co2_measurement_unknown_close` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `co2_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote | DE, EN, TR | 24 | Bestanden |
| `co2_unavailable` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `co2_unavailable hidden` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `co2_unknown` | Standard | DE, EN, TR | 6 | Bestanden |
| `duration_key=incomplete_data` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `entity_missing` | Raumkarte | DE, EN, TR | 6 | Bestanden |
| `forecast_cached` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `forecast_cached hidden` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `forecast_stale` | Klassisch, Geteilt, Standard | DE, EN, TR | 36 | Bestanden |
| `forecast_unavailable` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `forecast_unavailable hidden` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `formaldehyde_in missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `gust missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote | DE, EN, TR | 24 | Bestanden |
| `gust_conflict alone` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `gust_polarity_conflict` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `gust_polarity_conflict alone` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `gust_scope_uncertain` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `gust_time_conflict` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `gust_time_conflict alone` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `gust_time_uncertain` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `gust_value_conflict` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `gust_value_conflict alone` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `history_decision_history_could_not_be_enabled` | Historie | DE, EN, TR | 6 | Bestanden |
| `history_failurecount_history_source_s_unavailable_other` | Historie | DE, EN, TR | 6 | Bestanden |
| `history_history_entity_registration_could_not_be` | Historie | DE, EN, TR | 6 | Bestanden |
| `history_history_helper_registration_failed_after_repeated` | Historie | DE, EN, TR | 6 | Bestanden |
| `history_history_loading_failed_check_the_ha` | Historie | DE, EN, TR | 6 | Bestanden |
| `history_history_preferences_are_damaged_or_unreadable` | Historie | DE, EN, TR | 6 | Bestanden |
| `history_no_color` | Historie | DE, EN, TR | 6 | Bestanden |
| `history_recording_could_not_be_enabled_check` | Historie | DE, EN, TR | 6 | Bestanden |
| `history_unknown` | Historie | DE, EN, TR | 6 | Bestanden |
| `humidity_delta missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `humidity_in missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `humidity_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `incomplete_data` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `link grace` | Klassisch, Geteilt, Standard | DE, EN, TR | 30 | Bestanden |
| `link unavailable` | Klassisch, Geteilt, Standard | DE, EN, TR | 42 | Bestanden |
| `missing_value` | Historie | DE, EN, TR | 6 | Bestanden |
| `mold_risk missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote | DE, EN, TR | 24 | Bestanden |
| `no2_in missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `no2_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `o3_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `offline` | Remote-Popup | DE, EN, TR | 6 | Bestanden |
| `phase=start_unknown` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `phase=time_uncertain` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `pm10_in missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `pm10_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `pm25_in missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `pm25_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `rain missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote | DE, EN, TR | 24 | Bestanden |
| `recorder_excluded` | Historie | DE, EN, TR | 6 | Bestanden |
| `remote.offline` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `remote.stale_notice` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |
| `room_unavailable` | Übersicht | DE, EN, TR | 6 | Bestanden |
| `safety_impact=uncertain` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `surface_humidity missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote | DE, EN, TR | 24 | Bestanden |
| `surface_temp missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote | DE, EN, TR | 24 | Bestanden |
| `target missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `temp_in missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `temp_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `uncertain_detail` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `unreachable` | Übersicht | DE, EN, TR | 6 | Bestanden |
| `unsupported_units` | Historie | DE, EN, TR | 6 | Bestanden |
| `using_cached_data` | Klassisch, Geteilt, Standard | DE, EN, TR | 72 | Bestanden |
| `voc_in missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `voc_out missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote, Standard lokal, Standard Remote | DE, EN, TR | 36 | Bestanden |
| `wind missing` | Klassisch lokal, Klassisch Remote, Geteilt lokal, Geteilt Remote | DE, EN, TR | 24 | Bestanden |
| `window_contact_unavailable` | Klassisch, Geteilt, Standard | DE, EN, TR | 36 | Bestanden |
| `window_contact_unavailable hidden` | Klassisch, Geteilt, Standard | DE, EN, TR | 36 | Bestanden |
| `window_state_unknown` | Klassisch, Geteilt, Standard | DE, EN, TR | 18 | Bestanden |

## Wiederholung

Das Skript [v0123_prepush.cjs](../tests/browser/v0123_prepush.cjs) benötigt Node.js, Playwright und Chromium. `CHROMIUM_PATH` kann auf eine lokale Chromium-Installation zeigen. Über `LB_PREVIOUS_CARDS` lassen sich entpackte Projektverzeichnisse älterer Versionen zum Speichertest einbinden. Verwende das Pfadtrennzeichen des Betriebssystems. Mit `LB_CHECKS_FILE` kann das Skript jede einzelne Beobachtung als JSON ausgeben.

Die zusätzlichen Kontrollen prüfen auch die Trennung von amtlichem Text, Sperrhinweisen und technischen Zusatzzeilen. Weitere Testfälle prüfen gültige Messwerte einschließlich Null, ausgeblendete Felder, alte Gegenstellen, Wiederverbindung und die Bedienung der Karten.
