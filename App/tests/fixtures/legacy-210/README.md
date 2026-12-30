# Historical backend snapshots for the 2.1.0 database tests

The published 2.0.0 backend tree at `fc748950` is byte-identical to the first
snapshot (`c2276ec1`). The other five intermediate development commits were
never published on main. These test-only deltas contain only the changes under
`App/backend/snow_app`. They carry no Git history, environment or runtime data.

From that subdirectory, the original checkout generated each successive file
with `git diff --relative --no-renames --full-index --no-ext-diff --no-textconv --no-color -U0 OLD NEW -- .`.
The tree IDs in `trees.json` come from `git rev-parse NEW:App/backend/snow_app`.
The fixture replays the patches only into an empty temporary Git index, verifies
every tree before extracting it and never substitutes a nearby or newer reader.
A complete history through the released 2.0.0 commit is required.
