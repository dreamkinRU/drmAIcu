# AGENTS.md — Visual development lane, drmAIcu 6.0

## Scope and authority

These instructions apply to external coding agents working on the visual source tree, not internal agents of the installed application. Read [ROADMAP_CONSOLIDATED](../../docs/ROADMAP_CONSOLIDATED.md), [HANDOFF](../../docs/HANDOFF.md), and [Visual Architecture 6.0](../../docs/VISUAL_ARCHITECTURE_6.0.md) before starting. The Product Manager assigns tasks, priorities, scope, dependencies and acceptance criteria; the Product Owner approves product decisions and merges. No authority is granted by this file alone.

Own UI/UX, React/TypeScript presentation, CSS/SVG, design tokens, skin and layout engines, element/effect libraries, Visual Studio, Runtime, visual audit, performance presentation and visual tests. Do not edit Core, Rust services, Tauri shell, security, persistence, agent infrastructure, shared contracts, protected CI, or release versions without a separately coordinated task and authorization. Request required changes from the corresponding owner via PM. Do not overwrite another agent's work.

## Visual requirements

- Preserve the two owner reference layouts as factory design targets; use real HTML/CSS/SVG and components, not screenshot backgrounds. No mandatory 3D or WebGL.
- Visual Studio is embedded in general settings, with basic and advanced modes. Runtime does not depend on Studio. No AI/LLM for the skin editor; drmAgentVisial is distant backlog only.
- Mandatory audit after manual theme edits. Visual Auditor rules have stable IDs, conditions, severity, fixes; Core Rules protected, Default Rules editable, Custom Rules user-defined.
- Rule Validator independently checks rules before activation. Never let editable rules disable validator or protected checks. FAIL/UNAVAILABLE must not be reported as PASS.
- Performance Inspector prioritizes Invisible Optimization, remeasures, then offers visible alternatives; user chooses. Use Decision Assistant Pattern: issue, evidence, options, comparison, choice, verification, rollback.
- Keep existing i18n, test IDs, accessibility, permission and UI contracts. Do not claim measurements or successful tests without execution.

## Workflow

One assigned task, one temporary branch and isolated worktree where supported. Confirm open PR and current base before writing; no direct main push, force push or self-merge. Keep changes inside task scope; use separate coordinated PRs for cross-module dependencies. Follow existing HANDOFF and CI requirements; preserve approved baselines and report failures. PM coordinates acceptance and handoff, repository owner decides merge. Report direct links to PR, files, commits and checks. Update roadmap append-only; do not mark implementation DONE for specifications. Do not silently change version or release status.

Internal application agents have separate profiles, policies and permissions; do not load this file as their default instructions. If an internal agent is separately authorized to work on this repository, it must respect repository instructions for that task without acquiring additional rights.
