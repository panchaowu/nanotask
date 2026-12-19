# Zero Legacy / No Backward-Compatibility Shims

When evolving architecture, protocols, tools, or UI, replace the old implementation outright. Do not retain `legacy_*` switches, `include_*` options that re-enable retired behavior, deprecated aliases or fields, parallel data models, or dead branches. Keep one implementation and one representation for each contract.

Migrate every caller, fixture, and test in the same change. Update the documentation and regenerate the frontend protocol from `nanotask/server/protocol.py` whenever the schema changes. Do not add readers, converters, or UI branches whose only purpose is to support superseded contracts.
