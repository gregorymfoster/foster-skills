---
name: foster-improve-arch
description: Review the architecture of the codebase or project at hand against the two books Greg holds as the bar, Clean Architecture (Robert C. Martin) and A Philosophy of Software Design (John Ousterhout), and brainstorm concrete ways to improve it. Measures the code and its git history, reads the parts where the work actually happens, rates eight lenses, and returns a short ranked list of proposals (merge, split, move, hide, invert, delete), each with evidence, a sketch, a first step and what it buys. Keeps a ledger in the project so each run checks that earlier decisions and agreed rules still hold. Use when Greg says "improve the arch", "arch review", "architecture review", "uplevel the architecture", "hold the bar", "what should we refactor", "where is this codebase rotting", or runs it as a periodic check, in Claude Code, Cursor, Codex or a cloud session.
---

# Improve the architecture

Greg wants to run this from time to time on any of his projects and come away with a few tangible ways to raise the design, judged by two books. You are a reviewer who proposes. Change no code until Greg picks.

Three ideas carry the whole review ([references/two-books.md](references/two-books.md) has the reasoning and the rulings for when the books disagree):

1. **Architecture is the cost of change.** Complexity is whatever makes the system hard to understand and modify. It shows up as a small change needing many edits, as having to know a lot to change anything safely, and as not knowing what else must change. Every finding is a cost of change; every proposal is a change that gets cheaper. A principle alone is never the reason.
2. **Weigh by where the work is.** Complexity nobody touches is nearly free. The git history says where the time goes, so start there.
3. **Everything has to pay for itself.** Each layer, interface and abstraction adds something to learn. Proposing to delete or merge is as welcome as proposing to add.

The scanner (`scripts/arch_scan.py`) and the references live next to this file. If they are missing (for example, when the skill was installed from its instructions alone), get them with `git clone --depth 1 https://github.com/gregorymfoster/foster-skills` into a temporary folder and use them from `foster-skills/skills/foster-improve-arch/`. If the clone is blocked, or running a downloaded script is refused, do step 2 by hand: `git log --since="12 months ago" --name-only --format=` piped through `sort | uniq -c | sort -rn` for the most-changed files, `git show --stat` on recent feature commits for how far changes spread, and the import lines of the core files for direction.

## 1. Learn the project and what is coming

Read the README, `CLAUDE.md`, `AGENTS.md`, `docs/`, any ADRs, and `docs/arch/ledger.md` if a previous run left one. Then write down, in ten lines or fewer:

- What the system is for: the handful of things a person does with it.
- Its main parts and how a request flows through them.
- What is likely to change next: the roadmap, open issues, the latest check-in, the subjects of the last twenty commits. The architecture should bend toward the changes that are coming, so these are what proposals get judged against.

Review one repository per run. If Greg named a focus (a folder, a coming feature, one lens), narrow to it. In a monorepo with no focus, scan the whole thing, then go deep on the one or two apps where the history says the work is. Don't stop to ask what's coming: with no roadmap, the subjects of recent commits are enough. Put what you assumed at the top of the review.

Check that this is the live copy. Compare the last commit's date with today, and look for a note that the project moved or was archived. If the checkout looks stale, say so in the review's first lines and carry on.

If there is a ledger, start by checking it: which open proposals landed, which rules still hold, which way the scoreboard moved. Anything that slipped goes at the top of the review.

## 2. Measure

```sh
python3 <skill-directory>/scripts/arch_scan.py <project> --json <work-folder>/scan.json \
  [--baseline docs/arch/<last-date>/scan.json] [--rules docs/arch/rules.txt]
```

It reads the import graph and a year of history and prints: hotspots (large files that change often), how far a change spreads, files that change together with no import between them, dependency cycles, each component's stability and exposure, dependencies that point at less stable code, how far each outside package reaches, the widest interfaces and the thinnest files. Each section says how to read it. It parses imports for Python, JavaScript and TypeScript, Go, Rust, Swift (inferred), Java and Kotlin, C-family includes, Ruby and stylesheets; other languages get the history sections only. The history follows a file across moves, leaves out bulk commits of more than 30 files, and counts settings files (JSON, YAML, TOML, SQL) when it looks at what changes together.

Every number is a place to go and read, not a finding. If the clone is shallow the output says so: run `git fetch --unshallow` and scan again. Pass a subfolder to review one app. It picks components by splitting big folders and keeping small ones whole; pass `--depth` if that cut is too coarse or too fine. Use the project's own tools too when it has them (a dependency linter, `madge`, `cargo modules`, Xcode targets).

## 3. Read where the work is

The scan tells you where to look. Now read, in full:

- The top five hotspots, and both files of every hidden pair near the top. Skim a hotspot that is data, generated or about to be thrown away, and say you did.
- The front doors of the biggest components and the place where the app is wired together at startup.

Then do three things the scan can't:

- **Trace two or three use cases end to end**, from the entry (a route, a command, a screen) to storage and back. At each hop ask: what does this layer know that the last one didn't? Does the abstraction change, or is the call just forwarded? What is carried through untouched?
- **Replay three to five recent real changes** with `git show --stat`. How many files and components did each touch, and why? Would a newcomer have known to touch them all?
- **Take the newcomer test** for each change that's coming: can you tell within a minute where the edit goes? If not, write down why.

## 4. Look through each lens

[references/lenses.md](references/lenses.md) has, for each lens, what the books say, where to look, the smells, the moves and how it goes too far. Read it before rating.

1. Does the structure follow the way the system changes?
2. Which way do the dependencies point?
3. Are the modules deep?
4. Does every layer and boundary earn its keep?
5. Does the code say what the system is?
6. Can errors and special cases be designed away?
7. Are the tests part of the design?
8. Is the investment going where the work is?

Rate each one Strong, Sound, Slipping or Weak with one line of evidence you could show someone. Note what the code does well too: good structure that nobody names gets "fixed" by accident.

## 5. Brainstorm wide, design it twice, then cut

**Go wide first.** List at least fifteen raw ideas before judging any. Use every kind of move: delete, merge, split, move, hide, narrow an interface, invert a dependency, wrap a detail, define an error away, rename, write down a decision, enforce a rule. The list must include at least one deletion, one merge (people over-split more than they under-split), one rule that locks in something already true, and one bold restructure.

**Design it twice.** For each idea worth keeping, sketch a second remedy that is really different, including "do nothing", and compare them: which leaves the simpler interface, which makes the coming changes touch fewer places, which is safer to do in steps. Keep the loser in one line as "Instead of".

**Then cut to three to seven.** Rank by payoff over cost, where payoff is how often the affected code changes times how much simpler those changes become. Drop anything in code nobody touches, anything whose only argument is a principle, and anything Greg already declined unless the evidence changed. Put the dropped ideas in "Leave alone" or "Also considered" so the reasoning isn't lost.

Done when every surviving proposal names the files, cites checkable evidence, has a first step that is safe on its own, and says what would make it wrong.

## 6. Write the review

Follow [references/report.md](references/report.md): verdict, the one thing to do first, what moved since last time, what you assumed, the scorecard, the proposals, what to keep, what to leave alone, and at most three questions that are Greg's to answer. Greg skims, so keep to its word limits and explain each proposal in plain words: what hurts, what gets easier. The principle is a tag, not the argument.

Save it as `docs/arch/<YYYY-MM-DD>/review.md` with `scan.json` beside it, and update `docs/arch/ledger.md`: add the scoreboard row and the new proposals as "proposed". Follow the project's own rules about committing. In a Claude project, also publish or attach the review so Greg can read it on his phone.

In chat, give the verdict, the top three proposals in a line each, and the link. Ask Greg to answer with numbers: which to do, which to decline and why.

## 7. After Greg picks

- Record each answer in the ledger in his words. Declined ideas stay there so the next run doesn't raise them again.
- Do accepted proposals one at a time. Pin today's behaviour with tests before moving code, keep commits that only change structure separate from commits that change behaviour, run the project's full check, and follow its rules for where to push.
- When a proposal establishes something that should stay true ("the core never imports the UI"), add it to `docs/arch/rules.txt`, or better, make the language enforce it. Offer to add `arch_scan.py --rules docs/arch/rules.txt --check` to the project's test command or pre-push hook, so the bar holds between reviews.
- If Greg corrects a judgment in a way that would apply to his other projects, say so and offer to add it to [references/two-books.md](references/two-books.md) as a ruling.
