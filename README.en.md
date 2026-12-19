<p align="center">
  <img src="custom_components/lueftungsberater/brand/icon.png" alt="Lüftungsassistent" width="96">
</p>

# Lüftungsassistent

[Deutsch](README.md) · **English**

[![Community catalog](https://img.shields.io/badge/HACS-listed-41BDF5)](https://github.com/hacs/default/blob/master/integration)
[![GitHub release](https://img.shields.io/github/v/release/svemmiii/lueftungsberater?include_prereleases)](https://github.com/svemmiii/lueftungsberater/releases)
![Home Assistant 2026.6.0+](https://img.shields.io/badge/Home_Assistant-2026.6.0%2B-18BCF2)
[![License MIT](https://img.shields.io/github/license/svemmiii/lueftungsberater)](LICENSE)
![Alpha](https://img.shields.io/badge/Status-Alpha-orange)

**Know when to air your rooms – and when to keep the windows closed.**

Lüftungsassistent is an integration for **Home Assistant**. It combines your indoor sensor readings with weather, outdoor air quality and official warnings to provide understandable ventilation recommendations. Rather than relying on fixed schedules, it considers what is happening indoors and outdoors right now.

> [!IMPORTANT]
> **Alpha version:** The project is under active development and has not yet been tested with every device and warning provider combination. Its recommendations do not replace official warnings or your own assessment of local conditions.

**Requirements:** Home Assistant **2026.6.0 or later** · Marketplace or HACS for the recommended installation method · one temperature and one humidity sensor per room

## At a glance

| | What Lüftungsassistent offers |
| --- | --- |
| 🌡️ **Indoor climate** | Recommendations based on temperature, relative and absolute humidity; optional CO₂, pollutants and additional sensors |
| 🌤️ **Outdoor conditions** | Weather, rain, wind and outdoor air quality – optionally sourced automatically for your location |
| 🛡️ **Safety** | Official warnings, understandable reasons for safety locks and cautious handling of uncertain data |
| 🌙 **Night ventilation** | An additional outlook on when extended overnight ventilation might be beneficial |
| 🪟 **Window contacts** | Detects ongoing airing sessions, distinguishes minimum duration from success and prevents window state changes alone from misleadingly changing the room status |
| 📊 **Dashboard & history** | Compact room cards, a multi-room overview and an optional history card |
| 🏠 **Multiple installations** | Multiple local instances and optional access to a second Home Assistant installation via Tailscale |

The optional **Passive ventilation** room setting and limited local room learning can account for consistently good air conditions without treating inferred fresh-air exchange as confirmed window ventilation. Air exchange detection initially operates in observation mode. Suppressing a purely routine 24-hour ventilation recommendation also requires checking CO₂ fluctuations, measurement gaps and CO₂ sensor freshness. The setting shortens the required observation period when readings remain consistently good, but does not replace measurement evidence.

You do not need a large collection of sensors: **indoor temperature and humidity are enough to get started.** CO₂, window contacts, additional air sensors and your own outdoor sensors are optional.

In the **room air view**, unsuccessful airing intended to reduce humidity can result in **green with a recommendation to close the windows**, even if indoor humidity is still elevated. This does not mean the humidity issue has been resolved. In the **ventilation conditions view**, green instead means outdoor conditions are favourable for airing. See [ongoing airing and window contacts](docs/FUNKTIONEN.md#laufende-lüftung-und-fensterkontakte) for details (German).

You can select a motorised skylight as a **window contact** in the room settings. You can combine manually selected `cover` entities with binary contacts. The assistant reads their state and position when available. It never operates windows or blinds.

## Get started in a few steps

Lüftungsassistent is listed in the official HACS community catalog. You do not need to add the repository manually.

1. On Home Assistant **2026.11 or later**, open **Settings → Marketplace**. On **2026.6 through 2026.10**, open **HACS**.
2. Search for **Lüftungsassistent** or [open the catalog entry directly in your Home Assistant](https://my.home-assistant.io/redirect/hacs_repository/?owner=svemmiii&repository=lueftungsberater&category=integration).
3. Install **Lüftungsassistent** and restart Home Assistant.
4. Go to **Settings → Devices & services → Add integration** and select **Lüftungsassistent**.
5. Leave weather and warnings set to **Automatic** initially if you do not want to use your own sources.
6. Create your first room and select its temperature and humidity sensors.
7. Add the **Lüftungsassistent – Room** or **Lüftungsassistent – Overview** card to your dashboard.

Everything else, from custom warning sources to window contacts and notifications, can be added later. For existing installations, **update normally through Marketplace or HACS instead of removing the integration**. A Home Assistant backup is recommended before updating.

[**Detailed setup and options →**](docs/EINRICHTUNG.md) (German)

## What do the recommendations mean?

The assistant weighs several factors together: Is indoor air too humid? Would outdoor air help cool the room? Is CO₂ elevated? Would rain, wind or poor outdoor air quality make ventilation inadvisable?

Both views use the same underlying decision logic, but **their colours mean different things**:

| View | Green | Orange/red |
| --- | --- | --- |
| **Room air (`room_air`, default)** | Close the windows or keep them closed | Airing recommended / urgently needed |
| **Ventilation conditions (`ventilation`)** | Outdoor conditions are favourable for airing | Outdoor conditions are unfavourable to very unfavourable |

Yellow indicates a notice or an opportunity to air in the room air view, and limited outdoor suitability in the ventilation conditions view. Missing sensor data is marked in yellow in the notices, including when an optional window contact becomes unavailable. Both views display official safety locks separately.

Both views use the same decision logic. The room card also explains **why** it makes a recommendation. A genuine safety lock is displayed separately in white with a **🔒** and takes precedence over normal ventilation recommendations.

When several important reasons support the current recommendation, the room card cycles through up to three of them, one per hour. If a reading returns to normal or becomes unavailable, the card can switch once to a message about the earlier reading. That message stays in place for the rest of the hour even if the reading fluctuates. Measurements, data issues, changes to the recommended action, warnings and all-clear messages still appear immediately. Location-based learning also detects unusually low outdoor pollution. This alone never triggers a request to air the room.

For your own automations, enable the optional **Ventilation recommended** binary sensor for a local room under **Settings → Devices & services → Entities**. It is disabled by default. It turns on when the recommendation is to open a window or continue airing. A safety lock forces it off. It is unavailable when the room cannot be assessed reliably. **The sensor provides advice only. It cannot replace a complete safety system for motorised windows.**

[**More about the decision logic →**](docs/FUNKTIONEN.md) (German)

## Official warnings and window safety

An applicable official warning explicitly forecasting **gusts of at least 90 km/h** can block ventilation **30 minutes before the expected onset**. An applicable official instruction to close windows or avoid outdoor air can also trigger a safety lock. Location, validity period and restrictions are taken into account.

**Important:** Strong *measured* gusts without an applicable official warning affect the normal weather assessment but do not automatically trigger the same official safety lock. A warning colour alone does not mean an absolute window lock. Missing warning coverage is never presented as an all-clear.

Each displayed official warning indicates whether it triggers a safety lock, may trigger one later, does not trigger a lock or cannot be assessed unambiguously. Purely informational warnings are shown when the corresponding setting is enabled.

Automatic official sources depend on the country. In Germany, they include NINA; other supported regions use national services or weather warnings via CAP/MeteoAlarm or NWS. The types of warnings actually covered are indicated.

[**Warnings, safety locks and sources explained →**](docs/WARNUNGEN.md) · [**Provider coverage →**](PROVIDER_COVERAGE.md) (German)

## Cards and history

<p align="center">
  <a href="docs/images/room.png"><img src="docs/images/room.png" width="348" alt="Room card with ventilation advice, its reason and indoor and outdoor readings"></a>
  <a href="docs/images/history.png"><img src="docs/images/history.png" width="348" alt="History card with readings, room status timeline and expanded individual values"></a>
</p>
<p align="center"><em>Room card and history card</em></p>

<p align="center">
  <a href="docs/images/locations.png"><img src="docs/images/locations.png" width="430" alt="Locations overview showing Home and Motorhome"></a>
</p>
<p align="center"><em>Overview of multiple locations and rooms</em></p>

- **Room card:** Shows the recommendation and status in compact mode. The window icon on the right shows the contact state and toggles details. A yellow question mark indicates uncertainty. A neutral question mark means no contact is configured. Night ventilation notices and active safety locks remain visible. Background opacity can optionally be set to 0–100% in the visual editor; without an override, your theme is retained.
- **Overview:** Summarises multiple rooms; the detail card opens when selected.
- **History card:** Displays available historical readings. Additional history can optionally be recorded from the moment it is enabled – earlier values are not invented retrospectively.

[**Dashboard cards →**](docs/DASHBOARD.md) · [**Set up the history card →**](docs/HISTORIE.md) (German)

Select a point directly on the graph using your mouse or finger. The arrow below the graph remembers whether you want individual readings to be visible during normal use. Selecting the right edge or leaving the card untouched for five minutes returns it to the live view.

## Languages, data and privacy

The country map and 402 [DWD district warning areas](custom_components/lueftungsberater/assets/SOURCES.md) are bundled. NINA can resolve these German subregions on first use. Only when MeteoAlarm is first used, Home Assistant retrieves two [verified files](custom_components/lueftungsberater/assets/SOURCES.md) totalling about 31.5 MB in the background. These requests carry no location coordinates. A NINA-only installation or a remote-only receiver needs no such download. Previously configured settings remain intact. Moving or restarting does not cause a fresh transfer of an already valid edition.

The interface and the integration's own recommendations are available in **German, English and Turkish**. Original official warning texts are not automatically translated. The assessment of structured warning fields is independent of the interface language; free-text recognition still depends on supported language modules and wording.

Your own outdoor sensors take priority. If an automatic outdoor air reading becomes unavailable, other valid readings remain usable. Missing values are not invented. Integration diagnostics show data age, source changes and the status of the CO₂ model run, among other details.

Without Tailscale Remote, your room and Home Assistant sensor data remain local. Automatic weather, air quality and warning sources query external services using the location information needed for each request. A configured Tailscale connection transfers current, authorised room snapshots, but not the complete Recorder history.

[**Tailscale Remote →**](docs/REMOTE.md) (German)

## Documentation

The detailed guides are currently in German.

| Topic | Description |
| --- | --- |
| [Setup](docs/EINRICHTUNG.md) | Installation, sensors, settings, mobile locations and notifications |
| [Features](docs/FUNKTIONEN.md) | Indoor climate, weather, night ventilation, airing sessions and data quality |
| [Warnings](docs/WARNUNGEN.md) | Safety rules, official sources, limitations and multilingual CAP |
| [Dashboard](docs/DASHBOARD.md) | Room card, overview and display options |
| [History](docs/HISTORIE.md) | History card, example configuration, Recorder and retention |
| [Tailscale Remote](docs/REMOTE.md) | Setup, permissions, privacy and troubleshooting |
| [Frequently asked questions](docs/FEHLERBEHEBUNG.md) | Common problems and reporting guidance |
| [Translations](docs/UEBERSETZEN.md) | Language files, profile language and notifications |
| [Development report v0.12.3 Alpha](docs/ENTWICKLUNGSBERICHT-v0.12.3.md) | Reasons, window contacts, binary sensor, geographic data, timings and limitations |
| [Development report v0.12.2](docs/ENTWICKLUNGSBERICHT-v0.12.2.md) | Changes, data source research, tests, measurements and file list |
| [Changelog](CHANGELOG.md) | Changes by version, including v0.12.3 |

## Report issues and contribute

Something not working as expected? Please open a [GitHub issue](https://github.com/svemmiii/lueftungsberater/issues) and, if possible, include your Home Assistant version, the Lüftungsassistent version, affected sensors and relevant log messages. **Do not publish access tokens, location coordinates or other private information.**

The integration is labelled **Alpha**. Not every weather provider or country has complete official warning coverage.

**License:** [MIT](LICENSE) · **Releases:** [GitHub](https://github.com/svemmiii/lueftungsberater/releases)
