# Warden prompt (for any AI tool)

Paste this into Codex, Gemini, ChatGPT or any coding assistant that can read the project.

```text
Act as a newly appointed warden doing a census of this codebase. Change no code.
Every file is a cell; every function or class in it is a prisoner. Give each cell a number
(a01, a02 ... z99) in a table; do not rename any file.

For each prisoner, record: what it does, when it arrived (from git if possible),
where it works (what calls it, and whether anything that actually runs reaches it:
a server route, a scheduled job, a command, a test only), and whether it works when tested.

Then list, with cell number and line for each:
1. Cracks: files that do not parse, imports of files that do not exist, failing tests.
2. Twins: copied files or functions; say whether each copy is deliberate or has drifted, and which copy is ahead.
3. Idle prisoners: code nothing uses, with a suggested job for each (the exact place it should work), or "retire" if a newer prisoner does the same job.
4. Escaped prisoners: features promised in the plan, docs or to-do list that have no code. Mark each found / partial / escaped.
5. Next appointments: the 3 to 5 jobs worth doing first, each one change.

Do not fix anything. I will approve jobs one at a time; after each one, make only that change,
run the tests, re-run the census and show only what changed (the roll call).
```
