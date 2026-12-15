# What's new dialog (Strix Console 0.19.0)

**Why:** "vX available" only links to GitHub. Operators want to see, inside the Console, what changed between the version they run and the newest one before they update.

**Approved by Ralph (15 Dec):** the "What's new" dialog as proposed. The data comes from the same anonymous, 6-hourly GitHub check. Clicking the notice opens the dialog. Nothing on the page moves.

## Approaches
- **Release list from GitHub `/releases` (chosen).** One anonymous call replaces `/releases/latest`. It returns notes for every newer version, so there are no extra calls.
- Bundled changelog file: this only knows the past, so it can't show what is coming. Rejected.
- Link to GitHub only (today): the operator leaves the Console. Rejected.

## Design
- `app/updates.py` reads `GET /repos/<repo>/releases?per_page=20` instead of `releases/latest`.
  - Same cache (6 h, retry after 1 h) and same rules: stable `vX.Y.Z` only, with no drafts and no pre-releases.
  - `latest` is the highest stable version.
  - `/api/updates` gains `releases`: the stable releases newer than the running version, newest first, at most 10. Each has `version`, `date` (YYYY-MM-DD), `url` (github.com only, otherwise the releases page) and `notes`.
- Notes are cleaned on the server before they reach the page:
  - HTML tags and images are removed.
  - A markdown link whose target is not `https://github.com/…` keeps its text only.
  - Notes are cut at 4,000 characters, ending with "…".
- UI:
  - The sidebar notice and the Settings "vX available" become buttons that open a `Modal` titled "What's new since vY".
  - It shows one section per version (version, date, notes rendered with the existing safe `Markdown` component, and "Read on GitHub").
  - At the bottom: "How to update" with the four-service steps, and a link to the update guide.
  - Escape and the backdrop close it. With no release notes (GitHub down mid-way), the buttons stay links to GitHub as today.
- Copilot: `console_update` also carries the versions and their notes, so "what's new" can be answered.

## Left to the builder
Exact styling, within ui-guidelines (Modal, no layout shift, link arrows).
