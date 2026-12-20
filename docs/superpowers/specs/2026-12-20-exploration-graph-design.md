# Exploration graph on React Flow (UI 0.25.0)

## Intent
The owner wants the assessment's Graph tab to feel like ARTEX's exploration graph: a canvas you pan and zoom, with a
minimap, controls, coloured typed nodes and labelled lines, where clicking a node shows its chain and its details. The
0.17.0 Graph is a fixed four-column HTML grid with SVG lines, folds past 30 agents and has no pan, zoom or overview.

## Decided with the owner
- Library: React Flow (`@xyflow/react` 13, MIT), the same library ARTEX's UI and our Grow editor use.
- Our own code. ARTEX is AGPL-3.0: we read how it works, we copy none of it.
- Same shape as ARTEX: columns left to right, dotted background, minimap, +/−/fit controls, legend.

## Nodes and lines (from the events record we already have)
| Node | From | Shows |
|---|---|---|
| Start | the assessment | goal and targets |
| Agent | `data.agents` | name, task (2 lines), status pill, steps, finding count |
| Learned | `note` events per agent | the note title |
| Vulnerability | `data.findings` | severity pill, title |
| More | notes past 4 per agent | "+N more notes" (opens the agent's sheet) |

Lines: spawns (green, parent agent or Start → agent), learned (amber, agent → note), proves (red, agent → finding;
Start → finding when no agent was recorded).

Layout: each node one column right of what points to it; in a column, nodes sit in the order of the node they come
from, agents first, then notes, then findings. Computed in a pure module (`graph-model.js`), tested with node.

## Behaviour
- Click an agent: its chain (ancestors and everything under it) stays bright, the rest dims, and the existing agent
  sheet opens under the canvas. The agent filter does the same. Click a finding: the finding dialog opens.
- The canvas has a fixed height (640 px, 460 px on phones), so the page never moves; it opens at a readable zoom on Start (like ARTEX), and the fit button shows the whole run.
- Scroll wheel zooms only with Ctrl/⌘ (page scroll keeps working); drag pans; pinch zooms on touch.
- Reduced motion: no animated lines, no animated fit.
- The Graph code and React Flow load only when the Activity panel opens (already a lazy chunk).
- Timeline, Coverage and older runs (Timeline only) are unchanged. The Activity panel still shows on finished runs
  only, so the graph doesn't need live updates.

## Approaches considered
1. React Flow with our own column layout (chosen): matches ARTEX and Grow, small layout code, no extra layout library.
2. React Flow + dagre/elk auto-layout: nicer crossings on huge graphs, but another dependency for little gain here.
3. Keep the HTML grid and add pan/zoom by hand: most code, still no minimap; the owner asked for the ARTEX feel.

## Left to the builder
Exact sizes, colours from the existing palette, node card styling.
