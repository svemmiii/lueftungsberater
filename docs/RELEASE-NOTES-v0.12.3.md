## v0.12.3 – Alpha

### New Features

- Added detection of unusually low outdoor pollutant levels using the existing location-based learning system. A low reading alone does not trigger a ventilation recommendation.
- Added support for manually selected cover entities as window contacts, including motorised skylights. Covers and binary contacts can be used together.
- Added an optional read-only **Ventilation recommended** binary sensor for each locally evaluated room. It is disabled by default. It provides advice only and cannot replace a safety system for motorised windows.

### Improvements

- Verified individual warnings survive incomplete inventories within their existing expiry limits. Unresolved geographic details are rechecked locally after installation.
- Held GPS reports no longer restart warning retrieval on each evaluation. District lookup uses the accepted point.
- Contact identity and observed time are preserved across restarts. Remote room cards withdraw stale recommendations and retry temporary discovery failures.
- Configured outdoor measurements stay visible during outages. Current rain and forecast timing are separate.

- The room card now shows the actual window state in the details button. It preserves the existing per-room expansion setting in the same browser profile. The overview popup always stays expanded.
- Contact events use Home Assistant timestamps and are processed in order. A close after 299 seconds remains a short airing even if processed after five minutes. A gap between windows starts a new session. Unconfirmed time cannot complete the minimum.
- Remote cards can distinguish configured measurement fields from absent ones without receiving local source IDs. Cached contact data is marked as uncertain.
- Technical notes in explanations, duration estimates, official warning annotations and history use the theme warning colour and a dotted underline. Official text retains its original styling.

- Reduced redundant work within each room update when checking stable air, evaluating ventilation needs and scheduling the next explanation. New readings and warnings are evaluated on every refresh.
- The room card rotates between up to three relevant explanations at one-hour intervals. It uses the current measurements and the final recommendation for the selected view.
- Remote rooms use the explanation selected by the source installation. Changes to the explanation alone do not add Recorder state rows.
- Updated technical data availability messages to match the existing warning style across card layouts.
- Preserved immediate updates for official warnings, all-clear messages, safety locks and changes to the recommended window action.

### Bug Fixes

- The optional ventilation status sensor follows the shared contact tracker again. Only observed open time can complete the CO₂ minimum. A restart cannot transfer an unverified session to a different contact.
- Delayed fixes cannot roll back a newer GPS position or extend the original holding period.
- Warning withdrawals require exact, effective references. Conflicting duplicates and unrelated or invalid details cannot silently clear confirmed local warnings. Verified region changes also trigger local checks of previously successful results.
- Remote instance dialogs discard withdrawn access and stale advice. Narrow cards keep the contact button usable. Rain readings, the current assessment and forecast timing have separate source links.

- A malformed CAP polygon or circle no longer hides a confirmed match in a separate shape, regardless of order. An incomplete exclusion remains uncertain.
- Ambiguous polygon selection parameters no longer select the first value. The area check also detects self-intersections, overlaps and repeated non-adjacent vertices even when the signed area is nonzero.

- Fixed ordinary HTTP requests starting too close together when a background task starts late. Urgent warnings can still bypass spacing. Existing startup and deadline exceptions are preserved.
- Fixed repeated changes to the wording of an explanation when readings fluctuate or go missing. If the original statement no longer applies, the card can switch once to a neutral message until the original hour ends. This also applies to the standard explanations and survives a restart.
- Kept weather cautions and all-clear messages visible immediately, even during an active explanation.
- The package includes the Natural Earth country database and an independent DWD layer for 402 German district warning areas. Home Assistant prepares the separate warning database in the background on first use of MeteoAlarm. Existing settings and identifiers are preserved. Approved updates are staged and verified before an atomic swap.
- Fixed two Ruff F402 findings in warning reference processing.
- Prevented a duplicate weather retry while a refresh is still pending. Corrected the simulated timing that could stall the retry test.

### Compatibility

- Existing configurations and entity IDs are preserved.
- The minimum supported Home Assistant version remains 2026.6.0.
- Cover access is read-only. The integration does not operate any devices.

### Known limitations

- This build is for private verification. The [licence review](LIZENZPRUEFUNG-MeteoAlarm.md) has not yet established permission for automated direct downloads and local processing by individual installations.

- The pinned 13 November 2026 pair contains 2,019 regions and 1,811 typed aliases. All active aliases have a target. The 71 former aliases and 68 missing targets remain unresolved. No raw inventory or historic register is bundled.
- An unverified location alone cannot trigger a new lock or confirm clearance. A technical warning appears on local and remote cards. See [sources and terms](../custom_components/lueftungsberater/assets/SOURCES.md) before redistribution.

### Acknowledgements

Thank you to @shennig84 for suggesting support for cover entities as window contacts in #1.
