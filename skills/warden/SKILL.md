---
name: warden
description: Warden census of a codebase - every file is a cell, every function/class a prisoner - to find what a vibe-coded build quietly lost before stacking more floors on it. Records what each piece does, when it came, where it works, then finds idle code, twins (copied or duplicate code), cracks (broken imports, unparseable files, failing tests) and escaped prisoners (features the plan promises that have no code). Appoints idle code to jobs one at a time and re-runs a roll call after each change. Use when the user says warden, census, prisoner, cell, roll call, "audit the codebase", "what's actually in this code", "find gaps", "what did the AI miss", "before we rebuild", or before a big new feature, refactor or rebuild of an AI-built project.
---

# Warden

A newly appointed warden walks every cell, notes who lives there, what they do, when they came and where
they work in the jail. Idle prisoners get a job, one at a time. When the jail is rebuilt, the prisoners
rebuild it, and learn to rebuild it again.

In code: **cell** = file, **prisoner** = function or class, **jail** = the project, **wing** = top-level
folder, **employer** = something that really runs (a service, route, script, CI job, npm script),
**twin** = duplicated code, **crack** = something broken, **escaped prisoner** = a promised feature with no code.

The point: AI-built code drifts. Features get rebuilt beside forgotten copies, half-wired, or promised and never
written. Adding floors on that is building on a cracked foundation. The census finds the cracks first.

## Rules

- **The census is read-only.** Change no code during it. Fixes happen only in the appointment step, one at a time, on the user's word.
- **Never rename files to number them.** Cell numbers live in `cells.tsv` in the register folder (and are reused from `docs/CELL_NUMBERS.tsv` if the repo already has one). Numbers are stable: a cell keeps its number forever.
- **Never delete "idle" code on your own.** Idle means nothing found calls it by name; dynamic calls (plugins, reflection, string lookups, templates) can hide real work. Read the code and search before calling it dead.
- **The script gives facts; you give judgement.** Do not restate script numbers as conclusions without opening the code behind them.
- Say what was not checked.

## Step 1: take the census

The script is `scripts/warden_census.py` inside this skill's own folder (the base directory shown when the skill
loads; for a personal install that is usually `~/.claude/skills/warden`).

```bash
python3 <skill folder>/scripts/warden_census.py <repo> [--plan PLAN.md TODO.md] [--run-tests] [--no-blame] [--runners DIR]
```

- `--plan`: plan, roadmap or to-do files. Their checklist items become promises to check. Unticked `- [ ]` items in every Markdown file in the repo, and TODO/FIXME comments in code, are collected anyway. Ask the user for the plan file if the project has one outside the repo.
- `--run-tests`: runs the project's own test command once (pytest, npm test, go test, cargo test) and records pass/fail as a crack. Run it in the background if the suite is slow.
- `--no-blame`: skip per-function arrival dates (git blame). Use it for a quick first pass on repos over ~500 files, then run again without it if dates matter.
- `--runners`: folders of shell scripts outside the repo that start real work (cron/launchd helpers).
- Output: `~/Documents/warden/<repo-name>/` (change with `--out`): `register.md`, `rollcall.md`, `cells.csv`, `prisoners.csv`, `cells.tsv`, `features.csv`, `features.tsv`, `latest.json` and `history/`.
- **Feature register** (`features.csv`): every feature the code really runs (services, scheduled jobs, web route groups, pages, commands), each with a stable number (F001 ...), its entry file and the cells it reaches. Numbers are kept in `features.tsv`, so a feature keeps its number in every later census.
- It works on any language: Python is parsed properly; JS/TS, Go, Ruby, Swift, Kotlin, Java, Rust, PHP, Dart and shell are read by pattern. If Python is older than 3.12, it re-runs itself under a newer one when it finds one, so newer syntax is not reported as broken.

## Step 2: walk the cells (your judgement)

Read `register.md` and `rollcall.md`, then the parts of `latest.json` you need. Then, opening the code each time:

1. **Cracks.** Open each one. Confirm it is real (not a file that exists but is ignored, not a syntax the script could not read). Real ones go first in the report.
2. **Twins.** `same file` and `same body` are copies. Decide for each: deliberate (snapshot, vendored, generated) or drift (one copy got fixes, the other did not). For drift, compare the copies and say which one is ahead. `same name` is only a hint; check the biggest ones.
3. **Idle prisoners and idle cells.** For each: what it was meant to do (docstring, name, git log of the file, the commit that added it), whether something calls it in a way the script cannot see, and a **suggested job**: the exact caller or route where it should work, or "retire" if a newer prisoner does the same job (name it).
4. **Unregistered features.** Compare the feature register with the project's own feature list or plan: features in code that no list mentions, and listed features marked removed that still run.
5. **Escaped prisoners.** Go through the open promises (`latest.json` → `promises`) and the plan. For each, search the register and the code for what delivers it. Mark **found** (cell:line), **partial** (what is missing) or **escaped** (no code). Skip items that are not code (calls to make, documents to send), and say you skipped them.
6. **"Working" is reachability, not proof.** Spot-check a few important working prisoners: does the route or service really call them with real data?

## Step 3: write the warden's report

Write `warden_report.md` in the register folder (and give the user its path). Keep it short and in plain words:

- Headcount (cells, prisoners, by status), census date and commit.
- Cracks (confirmed), each with cell number, file and what breaks.
- Escaped prisoners, then partial ones.
- Drifted twins, with which copy is ahead.
- Idle prisoners with a suggested job each.
- **Next appointments:** the 3 to 5 jobs worth doing first, in order, each one change.
- What was not checked.

If the user wants a spreadsheet, build it from `cells.csv` / `prisoners.csv` plus your judgements (use the xlsx skill).

## Step 4: appoint one at a time

Keep `appointments.md` in the register folder: order, cell:line, prisoner, job, status (proposed / approved / done / declined), evidence.

- Propose; the user approves each appointment. Do not batch them.
- For an approved one: make only that change, run the relevant tests, re-run the census, show the roll call lines for that prisoner, and record the evidence. Then stop and offer the next one.
- Fixing a crack or merging a drifted twin is also an appointment.

## Step 5: roll call before every new floor

Before starting a new feature on a project that has a register, re-run the census and read `rollcall.md`: new cells, prisoners that went idle, new twins, new cracks, cracks mended. Report drift in a few lines before building. After the feature, run it again so the new prisoners are in the register.

## Portable prompt

For other AI tools (no script), `PROMPT.md` in this skill holds the same method as one prompt.
