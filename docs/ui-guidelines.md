# Strix Console UI guidelines

Rules every screen follows. Check new and changed forms against them before a release.

## Forms

- **Space between fields.** Stacked fields keep at least 20px between the bottom of one input and the label of the next. A label must never touch the input above it. The general rule lives at the end of `frontend/src/style.css` (`form>…+…{margin-top:20px}`). New field types that sit directly in a `<form>` get added to that selector, not spaced one by one.
- Fields side by side use a grid (`.settings-two`, `.form-row`) with a visible gap; never two inputs edge to edge.
- Hints and notes (`.hint`, `.field-note`) sit close under the field they explain, and the 20px gap comes after them.
- Password managers only offer logins on persona sign-in fields (`data-fill=""`); every other input is marked as not a login (see `frontend/src/nofill.js`).

## Form factors

- Every screen works at phone (375px), tablet (768px) and desktop widths: no horizontal scrolling, no overlapping fields, touch targets at least 40px high. Check each changed screen at all three widths before a release.
- Buttons next to an input match its height.
- Model text (Copilot answers) is Markdown and is shown formatted: parsed to data by `markdown.js` and drawn as React
  elements by `markdown-view.jsx`, never as HTML. Links only for http(s) and in-app paths; wide tables scroll inside
  their own box. Raw `**` and `|---|` in an answer read badly and were the owner's complaint.
- Switching tabs never moves the tab bar on screen: measure it before, scroll by the difference after
  (`overflow-anchor:none` on the panel), and keep controls that only some tabs use in place with `visibility:hidden`.
  The bar jumped when a shorter tab made the page shorter, and the owner noticed.
- Don't offer a view the data can't fill: older runs have no Graph tab (no tasks, notes or finding owners) and open
  on Timeline.
- A wide diagram switches to a stacked layout by the width of its own panel (container query), not only the window:
  the four-column Graph overflowed an 800px-wide panel on a wide screen until it did. Lines are drawn only when there
  are columns to connect.
- An item that spans grid rows spans exactly the rows it needs (`grid-row: 2 / span N` set from the row count), never
  `span 999`: every implicit row gets the row gap, which left ten thousand pixels of empty space under the Graph.
- **Graphs are React Flow canvases** (`@xyflow/react`, as in ARTEX's exploration graph and our Grow editor): a fixed
  height so the page never moves, the scroll wheel scrolls the page (zoom with Ctrl/⌘ or the controls), a minimap, a
  legend, and positions computed in a pure, tested module (`graph-model.js`). The 0.17.0 HTML grid could not pan, zoom or
  show the whole run, and the owner wanted the ARTEX feel. Don't copy ARTEX code: it is AGPL. Cards that do something
  are buttons (keyboard users can't use React Flow's node clicks); on touch screens one finger scrolls the page and two
  move the graph, or a 460 px canvas traps the phone's scrolling; lines don't animate (dash offset isn't transform or
  opacity); every node id is unique even when the run's record repeats one.
- **Findings show while an assessment runs** ("Findings so far", 0.25.0), from the live progress, with the tracked
  fields only (never PoC or HTTP); the owner saw ARTEX list them live and ours only at the end. The panel appears with
  the first finding, new ones arrive at the end of a fixed-height pane, and each keeps its place in the run as its key,
  so nothing moves or closes under a reader.
- A list of many siblings folds after a fixed number and says what is folded, findings included ("28 more agents ·
  2 findings"); folding only by depth did nothing for one agent with forty children.
- A row of buttons wraps on narrow screens (`flex-wrap`); three buttons on a card overflowed at 375px until 0.16.0.
- Avatar initials sit centred in their circle at every size.

## Copy

- Placeholders and examples are generic (customer, seller, admin, `your-app.com`), never a real company or product: this is a public template.

## Releases

- The tab icon comes from `docs/icon.png`: `favicon.ico` (16/32/48), `icon-192.png` and a square `apple-touch-icon.png` in `frontend/public`, linked from `index.html` and served at `/favicon.ico` (`test_favicon`). Regenerate all three when the icon changes.
- Every UI rebuild increments the UI version (`VERSION` and `frontend/package.json`), shown in the sidebar footer.

## Alignment and spacing

- **One label style.** Every field label and group legend in a form uses the same size, weight and colour (12px, 450, `#c6cfd8`).
- **One baseline.** A count, badge or note next to a label ("3 of 3", "Optional") sits on the label's text baseline (`display:flex;align-items:baseline`), never floated or nudged with margins. Text in a row (icon + label + meta) is vertically centred on one line.
- **Sections never touch.** Sibling panels and sections on a page keep 24px between them (the rule lives at the end of `frontend/src/style.css`). A panel heading keeps 20px before its first field.
- **Cards side by side line up their text.** When one card's line holds a button and its neighbour's does not (Budget with Raise budget, Steps without), give both lines the button's height so their text centres at the same level (`.live-meters .budget-line{min-height:32px}`, `test_live_meters_ui`). Check it by comparing the text centres in the browser.
- **Card footers** align their left text and right actions on one centre line (`align-items:center`, no stray margins on children).

- **Side-by-side panels share one top edge.** A rule meant for stacked panels (such as `.panel+.panel{margin-top}`) must not apply inside a row or grid: reset it for the layout's children. Check it in the browser by comparing the panels' top edges, not by eye.
- **Notes and warnings span the whole form.** A provider note or warning sits below the row of fields it is about, full width, never squeezed under one narrow field.
- **No badge in the middle of a sentence.** A list row is a title, then one quiet meta line (status dot and plain text, separated by ·), with the action on the right and vertically centred. Badges go at the end of a row or in a header, never between words.
- **Focus rings are soft and follow the element's rounded corners** (`box-shadow`, not a square `outline` box with an offset) and only show for keyboard focus (`:focus-visible`). Never remove the keyboard indicator altogether.
- **News arrives in a fixed place.** Something that shows up after the page has loaded (a newer release) goes where it moves nothing: under the version at the bottom of the sidebar and inline next to "UI v…" in the Settings heading, never as a banner at the top of a page (`test_update_notice_ui`). Clicking it opens **What's new** in the Console's own dialog: each newer release's notes, newest first, then how to update (`test_whats_new_ui`).
- **No page footers.** The version is shown once, at the bottom of the sidebar, and stays visible (shortened to `v0.x.y`) when the sidebar is collapsed. A caveat that matters (for example, that allowlisting is not network isolation) goes next to the setting it is about.

## Editors and dialogs

- Never use the browser's `confirm()`, `alert()` or `prompt()`: they look foreign, can't be styled and show the
  site's address as their title. Ask with `ask({title, body, details, note, confirm, danger})` from `confirm.jsx`, which
  opens the Console's own dialog (above Copilot, Escape cancels only the question). The confirm button names the
  action ("Delete plan", "Start assessment"); destructive ones are red and Cancel has the focus.

- Create and edit forms open in a modal (`Modal` in `frontend/src/main.jsx`) over the page, never pushed into the page flow. Escape and a click on the backdrop close it; the page behind does not scroll.
- "Add X" to something first offers the existing X to pick from, with "Create a new X" at the bottom. Show what is already attached, and when there is nothing left to pick, say why instead of jumping silently to the create form.
- An edit dialog manages its own relations in place (for example the environment dialog lists its personas and can copy or create one), rather than pointing to a button elsewhere on the page.
- An icon that starts a line of text sits inline with it (`p>svg:first-child`), never on a line of its own.

## Wording

- Actions name what they do to which thing: "Start assessment", "Repeat last assessment", "Duplicate persona". Never a bare verb ("Run…") whose object the reader has to guess. Applications and environments are what you test; an assessment is what you start.
- Every concept heading (application, environment, plan, persona, assessment) has a help tip (`<Help>`) explaining it in one or two sentences.

- **A small control joins the row of the field it belongs to.** A logo, avatar or colour picker for a named thing sits on the same row as its name field (bottom-aligned, wrapping on narrow screens), not on a row of its own.
- **No empty sections.** A strip or panel whose numbers only exist later (cost, tokens, findings of a scan still running) is hidden until it has them; whatever in it matters now (the model in use) moves to the meta line.
- **Group a list by its filter when no filter is set.** A list with filter chips (personas by environment) shows one section per chip under "All", each heading a link to that filter; picking a filter shows the flat list, and badges that repeat the section heading are left off.

- **A link's arrow stays with its words.** An external link ends in its arrow icon (or `\u00a0↗`, a no-break space), and the link text never wraps away from it (`a[target="_blank"]:has(> svg){white-space:nowrap}`).
- **Raw output is closed by default.** Long technical output most people won't read (the worker console) is a collapsed section like Run configuration, with a one-line summary and a Copy button; it opens at its latest line.

## Live panes
- A pinned feed whose top row is cut by its scroll window fades that edge (`mask-image`) instead of showing a sliver. The header above a list (label and Auto-scroll) sits on one centre line, close to the list: a parent's flex `gap` must not separate them.

- Lists that grow while you watch (agent steps, worker output, chat) have a fixed height and scroll inside themselves, with an Auto-scroll switch. New lines never push or jump the page (`useFollow`, `FollowToggle`).
- Component classes carry their component's name (`live-steps-pinned`); a bare utility word such as `fixed` or `hidden` collides with existing utilities.

## Charts and the Overview
- The Overview answers "is it getting safer?" first (open now against 30 days ago, the trend, each environment's
  finished tests), then "what is running", then spend. A new block goes where it fits that order, not on top.
- Charts are plain SVG from a pure model (`overview-model.js`, tested via node): `width:100%` of their card, never NaN,
  nothing drawn when there is nothing to draw. Each chart has a `role="img"` label that says what it shows in words.
- Down is good: fewer open findings shows green, more shows orange. Never colour a rise in findings as success.
- Live panels on the Overview poll at most 3 running assessments, every 10 s; the assessment page polls faster.
- Dates in charts use the reader's own time zone (`Intl.DateTimeFormat`); the server counts "days ago".

## Motion

- Panels that open and close move both ways: the Copilot drawer slides in and out on every open, not only the first time it mounts.
- The sidebar collapse morphs with the View Transitions API (the browser animates snapshots using transform and opacity), and is instant with reduced motion or where it is not supported. Never animate `width` with a CSS transition.
- Keep durations between 120 and 250 ms (`test_motion` enforces this).

## One configuration, every place

- A setting that can be chosen when starting an assessment (Strix skills, source repository, model, limits) can also be chosen in an assessment plan. When one form gains an option, add it to the other in the same change.

## Copilot and dialogs

- Copilot stays reachable over every dialog: its button and drawer sit above the dialog backdrop, the dialog moves left
  while the drawer is open, and Escape typed in Copilot never closes the dialog.
- Every field a form offers is shared with Copilot and accepted from it (plans: skills, source, history brief too), so
  "help me pick skills" fills the boxes; the operator still reviews and saves.
- Every page tells Copilot what it shows (`useCopilotView`, plus `useCopilotDetail` for parts that load on their own such
  as live progress) and which actions it offers (`useCopilotActions`). Limits shown on screen (steps, budget, time) are in
  that data, so Copilot never says it can't see them. A dialog registers with `{overlay:true}` so it wins over the page
  beneath, whatever order React mounts them in.
- A page action reads its arguments in every shape a model sends through `action-args.js`: it finds report IDs and statuses by value, under any key name and at any depth (a real model sent "verdicts" with `finding_id` and `verdict`), never by fixed key names. A card with nothing it can read says so, has no button and shows **What Copilot sent**: never "Updated 0" (`test_agent_updates_parse`). The Copilot box takes 20,000 characters, enough for an agent's reply about a dozen findings.
- Page-level actions add up: an assessment offers its own actions and its findings list's together; an open dialog's actions replace them. A card for many items (an agent's reply about 12 findings) shows a readable table (`preview`), never raw JSON, and applies them with one click (`test_copilot_agent_reply`).
- Copilot proposes a page action as a card; the operator's click runs it. Copilot only opens pages itself, and only
  `/app/` ones. A page that can open one item from a link takes `?open=<id>` (Findings).

## Detail dialogs opened from a list

- **A list never moves under the operator.** Saving a status or a note keeps every row where it was, so the next item is still next. A server-side sort always ends in a unique tie-break (`…, f.title, f.id`); rows of one run share `last_seen`, and Postgres returns ties in any order, which moves a row after an update (`test_finding_refs`).
- **Findings carry their report ID.** An assessment's findings show the ID its reports use (`F-3`) on each row and in the dialog title, and are listed in report order, so an agent's "F-3 fixed" leads straight to the right finding (`report_refs`).
- A detail dialog opened from a list (a finding from Findings or from an assessment) steps to the previous and next item
  of that list with arrow buttons and "n of N" in its header, and with the Left/Right keys unless the focus is in a field.
- While the next item loads the dialog shows a skeleton, never the previous item's content, so nothing is saved to the
  wrong item.

## One-time secrets and paused things

- A secret the Console makes for you (a CI token) is shown once, with Copy and a ready-to-paste usage line, and says
  "It won't be shown again". Afterwards only its last four characters appear ("token …a9F2"). Rotating replaces it.
- Something that stopped by itself (a paused schedule) says why on its own row, in the operator's words ("Off: Plan
  changed by Sam on 12 Dec: review"), and the fix is one click on that row or in its dialog.
- An edit form starts only from values it can still show: a target, persona or plan that left the environment is
  dropped from the form (or replaced by the first valid choice), so the person is never stuck with a value that has no
  control to change it.
- An action taken inside a dialog refreshes the list behind it at once, not only on Save.
- An integration card says its state in words: what it is connected to ("Posts to #security", "Creates issues in
  Engineering (ENG)"), when it last delivered, who connected it, and, when it needs a person, why ("Needs reconnecting:
  Slack refused the webhook"). Anything it can't do (status not synced back) is said on the card with the reason.
- Anyone may turn a shared thing off; only its owner turns it back on or changes it. Others see it read-only, with the
  owner's name.

## Destructive actions

- Permanent deletes sit behind a safer first step (archive first, then delete from Archived), never next to everyday actions.
- They open a confirmation dialog that says how many items, what is removed, for whom, and that it cannot be undone. The
  confirm button names the outcome ("Delete for good"), is filled red, and sits right of Cancel; Escape cancels.
- The server enforces the same precondition as the UI (here: archived and finished), and keeps an audit record.

## Layout stability (no jumping)

Content the user is looking at never moves because something else appeared, disappeared or changed state. This is the
industry's Cumulative Layout Shift rule (Core Web Vitals) applied to every interaction, not only page load.

- **Swapped bars keep one size.** A bar that replaces another in place (the list header and the "N selected · Archive
  selected" bar) has the same fixed height in both states, and its buttons fit inside it.
- **Reserve space for what arrives later:** skeletons match the final content's size; counts, badges and status pills
  have a minimum width; an error or note that can appear under a field has its slot, or appears where nothing below it moves.
- **State changes don't resize:** hover, focus, selected and busy states change colour, background or shadow, never
  padding, border width or font weight. A button that shows a spinner keeps its width (the spinner replaces the icon).
- **New content appears without pushing:** toasts and confirmations overlay; new list rows arrive at the end or with the
  user's scroll position kept (`overflow-anchor`); live panes follow only when the user is already at the bottom.
- **Loading keeps the page's shape.** The heading, back link and anything already known (workspace name, labels)
  render at once; placeholders shaped like the content (a finding skeleton, tile skeletons, a title bar) stand where
  data will be. Never show a fake value (a "0" count) while loading. Parts that load in a second request (an
  environment's schedules) arrive together with their card, not after it.
- **Stepping between items keeps the frame.** A dialog that moves to the next item keeps its current height until the
  next item arrives, shows the placeholder inside, and loads the neighbours ahead so the step is usually instant.
- **Check loading with a slow server.** Run the mock with a delay on every API answer and look at each page while it
  loads, not only after.
- **Check it by measuring.** In the browser, read the `getBoundingClientRect().top` of the first visible row before and
  after the interaction (select a row, open a menu, show a note); it must not change. Do this for every new state.

## Before a UI change ships

1. Rules above: alignment, one label style, no badge mid-sentence, soft focus, motion both ways, layout stability.
2. The same option exists everywhere it can be chosen (New assessment and plans).
3. Check it in the browser at desktop width and at 375 px: no horizontal overflow, nothing jumps, top edges line up.
4. A static test pins the fix (`tests/test_ui_polish.py` collects these), and the full suite is green.

- **Giving a machine access says what it may do, in one line per choice**, with the limit and who is responsible on the same form; taking it away names what stops (schedules, running assessments) before it happens (`test_mcp_access_ui`).
- **A list's filter and grouping live in the address** (`?source=ci&group=source` on Assessments), so a refresh, a shared link or Back keeps the view; defaults stay out of the address. Filters are `filter-chip`s with their counts; a filter that matches nothing says so in one line, never an empty table. Select all picks only the rows shown (`test_assessment_source`).
