# Warden

**A census for AI-built code, before you stack another floor on it.**

When you build with AI, details get lost between sessions. A feature gets rebuilt beside a forgotten copy,
a function is written but never wired in, a plan item is ticked in chat but never coded. Each new feature is
another floor on a building whose cracks nobody has checked.

Warden walks the whole codebase like a newly appointed warden walking a jail:

- every **file** is a **cell**, every **function or class** is a **prisoner**;
- for each prisoner it notes **what it does, when it arrived, and where it works**: who calls it, and whether
  anything that really runs (a server route, a scheduled job, a command, CI) reaches it;
- then it lists what a vibe-coded build hides:

| Finding | Meaning |
|---|---|
| **Idle prisoners** | code nothing uses |
| **Twins** | copied files or functions, often one copy fixed and the other not |
| **Cracks** | files that don't parse, imports of files that don't exist, failing tests |
| **Escaped prisoners** | features your plan or to-do list promises that have no code |

Idle prisoners are then **appointed to jobs one at a time**, each on your approval, and after every change a
**roll call** shows exactly what moved. When you rebuild, you rebuild with the prisoners you already have.

The census is **read-only**: it changes no code and renames no files.

## Install

**Claude Code (plugin):**

```text
/plugin marketplace add sarangmaney/warden
/plugin install warden@warden
```

**Claude Code, Codex, Cursor and other agents that read Agent Skills:**

```bash
npx skills add sarangmaney/warden
```

**By hand:** copy `skills/warden` into `~/.claude/skills/` (personal) or `.claude/skills/` (one project).

**No install (ChatGPT, Gemini, any assistant):** paste the prompt in
[`skills/warden/PROMPT.md`](skills/warden/PROMPT.md).

## Use

In Claude Code, say `/warden`, or ask for things like "audit this codebase before we rebuild" or
"what did the AI miss?". Claude runs the census, opens the code behind each finding, and writes a report:
confirmed cracks, escaped features, drifted copies, idle code with a suggested job each, and the next three to
five appointments.

The census script also runs on its own:

```bash
python3 skills/warden/scripts/warden_census.py path/to/project --plan docs/PLAN.md --run-tests
```

| Option | Does |
|---|---|
| `--plan FILE ...` | plan or to-do files whose `- [ ]` items become promises to check |
| `--run-tests` | runs the project's own tests once (pytest, npm test, go test, cargo test) |
| `--no-blame` | skips per-function dates from git blame (faster on very large repos) |
| `--runners DIR ...` | extra folders of shell scripts that start real work |
| `--out DIR` | where registers go (default `~/Documents/warden/<project>/`) |

Output: `register.md` (the summary), `rollcall.md` (what changed since the last run), `cells.csv`,
`prisoners.csv`, `cells.tsv` (stable cell numbers a01, a02 ...), `features.csv` and `features.tsv` (the
feature register: every service, web route group, page and command the code really runs, with stable
numbers F001, F002 ... and the cells each one reaches) and `latest.json`.

## Languages and limits

Python is parsed properly. JavaScript/TypeScript, Go, Swift, Kotlin, Java, Rust, Ruby, PHP, Dart and shell
are read by pattern. Needs Python 3.9+ and nothing else; git adds arrival dates. On Python older than 3.12
it re-runs itself under a newer Python if one is found, so new syntax isn't reported as broken.

"Idle" means nothing calls it **by name**. Code reached through plugins, reflection or string lookups can look
idle, so check before deleting anything; the skill tells Claude to do exactly that.

## License

MIT. Made by [Sarang Maney](https://github.com/sarangmaney).
