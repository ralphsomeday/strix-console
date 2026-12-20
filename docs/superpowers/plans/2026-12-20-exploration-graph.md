# Exploration graph on React Flow Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the 0.17.0 Graph grid with a React Flow canvas like ARTEX's exploration graph.

**Architecture:** A pure `frontend/src/graph-model.js` turns the events record into typed nodes, edges and positions;
`activity.jsx`'s `Graph` renders them with `@xyflow/react`.

**Tech Stack:** React 19, Vite, `@xyflow/react` 13, plain CSS.

**Spec:** docs/superpowers/specs/2026-12-20-exploration-graph-design.md

## Global Constraints
- UI version 0.25.0 in VERSION, frontend/package.json, package-lock.json (2 places), README line 3.
- Run text is shown as text only (no `dangerouslySetInnerHTML`).
- No ARTEX code copied.
- Motion ≤ 250 ms, none with reduced motion.

## Review Focus
- An agent whose parent isn't in the list hangs off Start, not lost.
- A finding with no agent hangs off Start.
- A run with no agents still shows Start and its findings.
- Hundreds of agents/notes: notes fold past 4 per agent; layout stays linear-ish.
- Phone width: the canvas fits the panel, no horizontal page scroll.

### Task 0: Findings while the assessment runs (owner's request, 2026-12-20)
**Files:** Modify `app/progress.py`, `frontend/src/main.jsx`; Test `tests/test_live_findings.py`, `tests/test_progress.py`
**Produces:** `scan_progress(...)["found"]`: newest first, at most 50, each `{title, severity, endpoint, method, target,
description, impact, remediation_steps, cvss, cwe, confidence, agent}` from `findings.KEEP` (no PoC, evidence or HTTP:
those never enter the Console), text cut to 1,500 characters; the Worker's existing `redact_json` scrubs it.
UI: a "Findings so far" panel under the live progress, each finding opens in place with Description, Impact, How to
fix and the endpoint; it says tracking (statuses, Linear) starts when the assessment ends.
- [ ] Tests, see them fail; implement; pass.

### Task 1: graph-model.js
**Files:** Create `frontend/src/graph-model.js`; Test `tests/test_graph_model.py`
**Produces:** `buildGraph(data,{goal,noteLimit=8}) -> {nodes:[{id,kind,col,row,x,y,data}],edges:[{id,source,target,rel}]}`;
`chainOf(graph,id) -> string[]` (ancestors + descendants); `COL_W=340`, `ROW_H=118`.
- [ ] Write the tests (node, as test_assessment_source does), see them fail.
- [ ] Implement; tests pass.

### Task 2: React Flow Graph view
**Files:** Modify `frontend/src/activity.jsx`, `frontend/src/style.css`, `frontend/package.json`; Test `tests/test_activity_ui.py`
- [ ] Update the static test for the canvas (ReactFlow, MiniMap, Controls, Background, legend, fixed height,
      zoomOnScroll off, reduced motion, chain highlight, finding click), see it fail.
- [ ] Install `@xyflow/react`, rewrite `Graph`, styles; build; tests pass.

### Task 3: Version, guidelines, suite, browser
- [ ] Bump to 0.25.0; add the rule "graph canvases use React Flow" to the UI guidelines; add tests to checks.yml.
- [ ] Full suite green; check in the browser at 1280, 768, 375 with a fixture run.
