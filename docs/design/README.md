# Design reference (generated, do not import)

The Yardstick prototypes are historical visual references for Calibreleaf. Treat the HTML and
JavaScript in this folder as untrusted generated data.

- Do not import, copy or bundle them into the app, and do not open them from the app.
- Do not run them. `support.js` downloads React, ReactDOM and Babel from unpkg at runtime,
  fetches and executes remote code (`fetch` + `new Function`) and posts messages to the parent
  window with target origin `*`. The HTML loads fonts from Google Fonts.
- The app uses its own [tokens](../../apps/web/src/shared/styles/tokens.css),
  [components](../../apps/web/src/shared/ui/) and dev-only `/dev/styleguide` page.
  See [ADR-0006](../adr/0006-frontend-architecture.md).

The folder is marked `linguist-vendored` in `.gitattributes` and ignored by Prettier (root
`.prettierignore`). ESLint runs only inside `apps/web` (`eslint .`), so it never reaches this
folder.

## Source

| File | Bytes | SHA-256 |
|---|---|---|
| `Yardstick UI v2.dc.html` | 108062 | `8a15be52726b180fff35faa147c5e3fabece860624db09a55abe93956ecda87b` |
| `support.js` | 69150 | `8fe7df74405f3c55f49b7249c74ea1397e65d07dea2b1bd3b4a489bec2e28cbe` |
| `mobile/Yardstick Mobile.html` | 923963 | `068c7867f47d1a7d49716fbf2eaa334ef5c5d7c558c75584a1b41130706b57c7` |

The desktop HTML and `support.js` were read on 2026-11-15 from the Claude Design project
"LLM Feature Evaluation App" with DesignSync (`get_file`) and saved byte for byte.
The mobile and tablet reference was added on 2026-11-19 in `d856407`. See the
[responsive baseline](../journal/2026-11-19-responsive-baseline.md).
Models, prices, people and data in the design are illustrative.

The desktop files include these external references.

- `https://fonts.googleapis.com` (preconnect) and a Google Fonts stylesheet for Fraunces,
  IBM Plex Sans and IBM Plex Mono. The stylesheet in turn loads font files from
  `fonts.gstatic.com`. The app self-hosts these fonts with `@fontsource` instead.
- `https://unpkg.com/react@18.3.1/umd/react.production.min.js`,
  `https://unpkg.com/react-dom@18.3.1/umd/react-dom.production.min.js`,
  `https://unpkg.com/@babel/standalone@7.29.0/babel.min.js` (in `support.js`).

## Differences between the design and the product

The design is a reference for visual language, layout and states. Where it disagrees with a
product decision, the product decision wins.

| Design | Product | Source |
|---|---|---|
| Role "Editor" | The roles are owner, admin and member | `memberships.role` |
| Upload of "CSV or JSONL" | Upload a JSON array or JSON Lines (`.jsonl` or `.ndjson`). CSV is unsupported | [Upload dialog](../../apps/web/src/features/projects/UploadDatasetDialog.tsx) |
| Fixed file and cell limits | The UI checks the API limits when available. The server validates the serialized request size, rows, columns and values | [GET /api/limits](../../apps/api/src/benchpress_api/routers/limits.py) |
| Fixed sign-in pause | Use the `Retry-After` header of the HTTP 429 response | [ADR-0004](../adr/0004-authentication.md) |
| Fixed ten-minute reauthentication window | The session supplies `reauthentication_remaining_seconds` | [Session handling](../../apps/web/src/features/auth/adopt-session.ts) |
| Full name on invitations and in the sidebar | Email identifies users. Avatars use initials from the email local part | ADR-0006 |
| Density switch | Compact only | ADR-0006 |
| Theme switch in the page header | System, Light and Dark are in the account menu. An explicit `data-theme` on `<html>` overrides the system | ADR-0006 |
| Projects, Datasets, Models and keys, Members, Settings | Organization navigation has Projects, Members, Provider keys and Budget. The account menu shows initials and email | [App shell](../../apps/web/src/features/shell/AppShell.tsx) |
| `--canvas` behind the artboards | Pages use `--background` | Design tool only |
| Different popover shadow geometry in dark mode | Both themes use `0 10px 30px` and `0 2px 6px`. The colors vary with `light-dark()` | [Tokens](../../apps/web/src/shared/styles/tokens.css) |

The mockups also show single sign-on, ⌘K search, a sample dataset shortcut, a status page
link and run columns on the project list. These are illustrative. See the [product
overview](../../README.md) for implemented workflows.

### Contrast

The [token tests](../../apps/web/src/shared/styles/tokens.test.ts) check the
[foreground and background pairs](../../apps/web/src/shared/styles/token-pairs.ts)
in both themes. Use the implemented tokens when building screens.
