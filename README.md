# review-code

A plugin with one skill, `review-code`, a code reviewer for diffs, branches and PRs, for Claude Code, Codex, agy, Qwen Code and pi. It is based on Matt Pocock's two-axis `code-review` skill (Standards and Spec) and adds an evidence gate adapted from `critical-code-reviewer`. Findings are meant to carry `file:line` evidence and an evidence class.

Status: early version. The tier defaults are unvalidated. Do not rely on it for review results.

- **Review.** Four lanes look for problems: Defects, Standards, Spec and SOTA. Each axis has its own verifier. Pick the quick, standard or deep tier, or `--lean` for a cleanup pass only. Domain packs add checks per language and topic. Directory, repository and large diff targets are split into shards. Without subagents the review runs in serial mode.
- **Coverage.** No report exists until every requested line has been read. An interrupted review continues when you make the same request again.
- **Spec.** The skill looks for the issue, ticket or spec file behind a change itself.
- **Output.** Text, JSON or SARIF.
- **Posting.** `--comment` posts one COMMENT review to a GitHub PR or GitLab MR after you confirm the exact payload.
- **Fixing.** `--fix` applies confirmed fixes one at a time after you confirm the plan and the exact test command. A fix that fails its checks is reverted.
- **Reproduction.** For your own code, the skill can reproduce a confirmed finding with a failing test.

## Install

From GitHub:

```sh
claude plugin marketplace add davdittrich/review-code
claude plugin install review-code@review-code
```

To install from a local checkout instead, use `claude plugin marketplace add /path/to/review-code`.

The repository is its own marketplace (`.claude-plugin/marketplace.json`, source `./`).

Ask for a code review (the skill auto-triggers) or type `/review-code`, and name one target:

- a PR or MR, by number or URL;
- one commit, its id followed by `^!`;
- a range, `A..B` or `A...B`;
- `--staged`, `--unstaged` or `--repo`;
- a path, relative to the current directory. At the top level of the repository, `.` means the whole repository; in a subdirectory it means that directory.

A merged PR or MR is reviewed at its merge commit against that commit's first parent, with a synced main checkout. `--comment` cannot post to it. A rebase merge of several commits is refused; give the range instead.

The skill never asks for a spec: it finds one (see Spec discovery).

## Other hosts

This README describes Claude Code unless it says otherwise. The other hosts run the same skill through `skills/review-code/references/hosts.md`. The tested version is the minimum.

| Host | Tested | Install | Lost |
|------|--------|---------|------|
| Codex | 0.180 | `codex plugin marketplace add davdittrich/review-code`, then `codex plugin add review-code@review-code` | tool limits, turn ceilings, reply capture |
| agy | 1.6.4 | `agy plugin install https://github.com/davdittrich/review-code` | turn ceilings, reply capture, lean-ctx and codegraph in lanes |
| Qwen Code | 0.32 | `qwen extensions install https://github.com/davdittrich/review-code:review-code --consent` | turn ceilings, reply capture |
| pi | 1.12 with `pi-subagents` 0.91 | `pi install npm:pi-subagents`, then `pi install git:github.com/davdittrich/review-code` | turn ceilings, lean-ctx and codegraph in lanes, SOTA lane without a web tool |

The full review needs subagents; on pi that means `pi-subagents`, and without it the review runs in serial mode.

- **Models.** Finder and verifier share the host's model, and the report says so, unless you set them in `~/.config/review-code/settings`. The keys are those of Plugin settings; `agent_prefix` has no effect there. For example:

  ```
  finder_model=strata/nemochonk-gsq-rco-iq2_s
  verifier_model=high
  ```

- **Codex.** Codex blocks the network in its default sandbox. PR targets (`gh`) and commit, branch or range targets (`git ls-remote`) need it: set `network_access = true` under `[sandbox_workspace_write]` in `~/.codex/config.toml`.
- **pi.** The SOTA lane needs a web tool, set through `subagents.agentOverrides.review-code-sota.tools` in `~/.pi/agent/settings.json`, for example `["read", "mcp:<server>/<tool>"]`. Without one the lane is skipped.
- **Qwen Code.** `finder_model` and `verifier_model` take only a model grade that you configured in Qwen, such as `high`; any other value gives `Unknown model grade "..."`. A link to `skills/review-code` alone brings no agents: the skill then uses the built-in agent, which has no tool limits. Qwen ignores `allowed-tools`, so allow the script calls when asked.

  A run with no user (`-p`) needs `--approval-mode default --allowed-tools run_shell_command,web_fetch`, which allows every shell command. A narrower pattern does not match the skill's here-documents, and the `auto` mode refuses the step that records your trust answer.

## Requirements

- In Claude Code: 2.1.292 or later. This floor is provisional. The plugin is tested on 2.1.358, locally and in CI.
- `git`. Reviewing a commit, branch or range whose head is not checked out also needs an `origin` remote with `origin/HEAD` set, network access to read the upstream tip with `git ls-remote`, and the main checkout (not a linked worktree) on the upstream default branch at that tip; otherwise it refuses `no-upstream-remote`, `remote-unreachable` or `checkout-not-synced`. The last refusal also names a detached worktree in which you can run the review instead. For a pull or merge request whose base repository is a fork, the parent needs a local remote too, and the fork's default branch, also read live, must contain the parent's tip; otherwise the review refuses `checkout-not-synced`.
- `python3` 3.9 or later, for target pinning, the context ledger, the untrusted-text sanitizer and the reply-capture hook. Without it, PR and MR targets are refused because their text cannot be sanitized. Local diff targets are still reviewed, without commit messages or the Spec axis, and labelled triage.
- Reply capture: the plugin's hook (`hooks/hooks.json`, run with `python3`) stores each lane and verifier reply in `~/.local/state/review-code/captures` (the home directory of your account), mode 0700. `report.py ingest` and `verdicts` then read it with `--agent <agentId>`, and the model does not retype it. The directory is per user, not per repository, so the reply is found whichever directory or worktree the session started in. Each pinning run and the hook itself remove capture files older than 14 days. The hook never blocks an agent. The skill passes the reply on stdin when hooks are disabled, `python3` is missing, the hook cannot write to the account home, or `agent_prefix` is set.
- `gh`, for PR targets. PR text is read, sanitized and kept out of the main thread. With `--comment`, the review is posted to the PR through `gh api`.
- `glab`, for MR targets. MR reading and MR posting (`--comment`) are untested against a live GitLab.
- `gh` and `glab` also fetch issues named in commit or PR text.
- Optional: `bd` (beads), to read tickets named in commit messages.
- In Claude Code, headless `claude -p`: the default permission mode denies a prompt that makes the model call the Skill tool ("use the review-code skill ..."), with the bare result `Execute skill: review-code:review-code` and no detail. Pass `--allowedTools Skill`, or use the slash form `/review-code`.
- A tool that starts a subagent (`Agent` in Claude Code). The lanes and verifiers run as subagents. Without it the skill runs in the main thread (see Serial mode).
- Optional: the `codegraph` and `lean-ctx` MCP servers. They are accelerators, not dependencies: without them the lanes use their native tools.
  - `codegraph` (`codegraph_explore`, needs `codegraph init`) gives the navigation lanes (all but `sota` and `fixer`) source, callers and blast radius.
  - `lean-ctx` (`mcp__lean-ctx__*`, on every agent) gives search, raw reads and archive recovery. Its wildcard also grants shell, write and network tools: see Known limits in `skills/review-code/references/untrusted-input.md`.
  - Their results describe the working checkout, which can differ from the pinned tree, so evidence is still quoted from the pinned tree only.
  - The allowlist is the `tools:` line of each `skills/review-code/agents/*.md`. agy and pi take theirs from the stubs in `agents/` and `agents-pi/`.

## How it works

Scripts do the bookkeeping and subagents do the reading. The main thread follows the numbered steps in `skills/review-code/SKILL.md`, runs the scripts in `skills/review-code/scripts/`, and starts the agents defined in `skills/review-code/agents/`. The steps share one run directory (see Run directory).

```mermaid
flowchart LR
    T[Pin target] --> L[Build ledger]
    L --> P[Plan lanes]
    P --> N[Finder lanes]
    N --> I[Ingest replies]
    I --> V[Verify]
    V --> R[Report]
    R -.-> C[Post, with --comment]
    R -.-> F[Fix, with --fix]
```

| Step | Owner | What it does |
|------|-------|--------------|
| Pin target | `target.py` | Resolves the target to full commit SHAs and creates the run directory. |
| Build ledger | `ledger.py build` | Writes the context ledger and the lane inputs `inputs/defects.md`, `inputs/standards.md` and `inputs/spec.md`. Commit, PR and issue text passes through `sanitize.py` and lands in marked untrusted blocks. |
| Plan lanes | `plan.py` | Picks lanes, models, effort and domain packs for the tier and writes `plan.json`. |
| Finder lanes | `skills/review-code/agents/finder.md` (Defects), `standards.md`, `spec.md`, `sota.md` | Read their input file and the pinned code, then reply with candidate findings. |
| Ingest replies | `report.py ingest`, `capture.py` | The hook saves each reply; ingest checks each quote against the pinned file and rejects a mismatch. It reads the agent's transcript (under `~/.claude/projects`, or `CLAUDE_CONFIG_DIR`) to see which lines the agent was given. It also counts `inspected_unmatched`, the inspected entries that name no pinned or changed file. The skill reports a nonzero count, which never changes the verdict. |
| Verify | `skills/review-code/agents/verifier.md`, `spec-verifier.md`, `report.py verdicts` | Re-derive each candidate from source and record it as confirmed, refuted or unverifiable. |
| Report | `report.py render` | Writes the text, JSON or SARIF report to the run directory and prints it, bounded. |
| Post, fix, reproduce | `post.py`, `fix.py`, `repro.py` | Run only after you confirm (see Posting, Fix mode and Reproduction). |

## Tiers and flags

| Flag | Effect |
|------|--------|
| `--quick`, `--standard`, `--deep` | Pick a tier. The default is `standard`. |
| `--lean` | Runs only the Standards lane and its verifier, for a cleanup pass. It is a flag only, not a `default_tier` value. The report says that Defects and Spec were skipped. |
| `--sota`, `--no-sota` | Add the SOTA lane to any tier except `lean`, or remove it. |
| `--ai` | Loads the LLM-generated-code pack. |
| `--serial` | Forces serial mode. |
| `--strict` | Lowers the evidence floor to `inferred`, so a concern that the verifier re-derives from source is lifted into an `inferred` finding. |
| `--sweep` | Lists other uses of a finding's quoted line outside the diff. |
| `--nit` | Adds a Nit severity for strict adherence to the repository's own standards (see below). |
| `--own`, `--external` | Answer the trust question up front, so the skill does not ask it. |
| `--since-last` | Reviews a GitHub PR you already reviewed from the head of your last review. Without an earlier review, or when the PR is merged, it reviews the whole PR. |

The flags for other steps are described with them: `--rubric` in Spec discovery, `--json` and `--sarif` in Output, `--comment` in Posting, and `--fix` and `--fix-tests` in Fix mode.

A Standards nit quotes a rule from a repository file (read from the merge base) or a norm that the scripts count in the code (at least 20 lines, the other idiom the majority). A Defects or Spec nit is a trivial finding that passes its own lane's evidence gate. It quotes no rule or norm, is grouped by its category and is verified like any other finding. Nits never change the verdict, and `--fix` ignores them. The text report lists at most 15 groups (a rule, a norm or a category). A diff review reports changed lines only; a `--repo` or path review also reports pre-existing nits. `--nit --lean` gives a nits-only pass.

| Tier | Lanes | Finder | Verifier |
|------|-------|--------|----------|
| quick | Defects, Standards | sonnet, medium | opus, medium |
| standard | Defects, Standards, Spec | sonnet, high | opus, medium |
| deep | Defects, Standards, Spec, SOTA | opus, xhigh | sonnet, high |

These values are unvalidated defaults: `evals/` holds a harness, but no baseline has been recorded behind them. The Finder column covers the Defects, Spec and SOTA lanes. The Standards lane runs on haiku, high in every tier (see `standards_model`) and carries the lean-code (Ponytail) checks. The reasons for each choice are in [Why these models](#why-these-models).

Domain packs load by file type or by what the changed lines contain: Python, R, JS/TS, SQL, data migrations, security/OWASP, concurrency, API compatibility, test quality and, with `--ai` or `--deep`, LLM-generated code. Only the lane prompt and the verifier handoff enforce a pack's do-not-flag list; no code does.

Lanes, caps, packs and serial mode in full: `skills/review-code/references/lanes.md`.

## Why these models

The defaults follow a published comparison of Claude Haiku 5.5, Sonnet 5.5 and Opus 5.5 for code review. The figures below come from the primary pages, read on 2026-12-05. They are third-party results on other code bases, not a measurement of this plugin: the `evals/` harness still has no recorded baseline.

| Choice | Default | Why | Source |
|--------|---------|-----|--------|
| Routine tiers use Sonnet | `quick`: sonnet, medium; `standard`: sonnet, high | On 13 PRs with known bugs, Sonnet 5.5 caught 6 (46.2%) at 41.2% precision. On the Bito benchmark, Sonnet at high effort closes half of its gap to Opus and costs about half as much. List price is $2 in and $10 out per 1M tokens, against $4 and $20 for Opus. | [1], [3], [5] |
| Risky diffs use Opus | `deep`: opus, xhigh | Opus 5.5 caught 8 of 13 (61.5%) at standard effort and 10 of 13 (76.9%) at max effort. Precision was 66.7% at standard and 52.0% at max. Bito reports Opus ahead of Sonnet by seven to twelve points on design reviews and unwritten failure modes. | [2], [3] |
| The verifier is Opus on `quick` and `standard` | opus, medium | A verifier on another model than the finder keeps one model's blind spots from passing both stages. Opus at medium or high agreed best with ground-truth labels in a study of plausible-but-wrong patches. | [4] |
| Haiku runs only at high | Standards lane and `spec-finder`: haiku, high | Bito found Haiku at medium swings task scores about three times as much between sessions as at high. On one task it scored 59% at medium and 84% at high, and a session cost went from $0.009 to $0.014. On the final audit it scored 71% against 82% for Opus. Haiku's list price is $0.10 in and $0.50 out per 1M tokens for prompts up to 100K, and $0.50 and $2.50 above that. | [3], [6] |
| Tests stay in the loop | none | In the same study every model and effort setting accepted at least 45% of wrong patches. No setting is a strong gate on its own. | [4] |

Limits of this evidence:

- The `deep` finder stays at `xhigh`. CodeRabbit tested Opus at standard and max effort, and Bito at medium. Neither tested `xhigh`, so this value is a judgement between the two.
- Bito tested Sonnet at medium and high only. No source here supports a claim about Sonnet at `xhigh` or `max`, so the plugin does not use those levels by default.
- Bito's Haiku figures come from single tasks and one benchmark. Treat the 59% and 84% scores as an example of the effect, not as a rate.
- Prices are the vendor list prices on the cited dates. They change.

Sources (all read 2026-12-05):

1. CodeRabbit, 2026-09-28, [Sonnet 5.5 vs Opus 5.5 Code Review Benchmarks](https://www.coderabbit.ai/blog/sonnet-5-5-model-review).
2. CodeRabbit, 2026-09-22, [Claude Opus 5.5 Code Review Benchmarks](https://www.coderabbit.ai/blog/opus-5-5-model-review). It also lists the Opus 5.5 price.
3. Bito, 2026-10-09, [Haiku 5.5, Sonnet 5.5 or Opus 5.5 for coding](https://bito.ai/blog/claude-haiku-5-5-vs-sonnet-5-5-vs-opus-5-5/).
4. Shen, Zhang and Wang, 2026-11-25, [How Much Effort Does an AI Code Reviewer Need?](https://arxiv.org/abs/2611.33639), arXiv:2611.33639v1.
5. Bito, 2026-09-29, [Claude Sonnet 5.5 vs Opus 5.5](https://bito.ai/blog/claude-sonnet-5-5-vs-opus-5-5/).
6. Anthropic, 2026-10-07, [Introducing Claude Haiku 5.5](https://www.anthropic.com/claude-haiku-5-5).

## Cost and caps

Before a costly run, the skill shows calls and token estimates, never prices. The `deep` tier, `path` and `repo` targets and sharded diffs show a preview and ask Run or Stop before any lane starts. The preview states the shard count and the lane calls. A headless run cannot be asked, so it prints the preview and runs on without a bound.

Cost scales with the repository and the selected tier. Each shard gets a Defects and a Standards lane call; a shard is a part of a `repo` or `path` target, or of a diff above 40 included files or 400000 bytes of their sections. The Spec lane runs once over the whole target. Every candidate is verified, with one verifier call per 5 candidates of a shard and verifier agent. A cheaper tier (`--lean`, `--quick`) runs fewer lanes at lower effort, but it does not cap the shards or the verifier calls.

A report exists only after every requested line is read. The script compares the tool results in each agent's transcript with the text the lane was given ([ADR 0004](docs/adr/0004-prove-what-a-lane-read.md)). Lines that nobody read go to new, smaller calls, which also cost tokens. The Spec lane also owes an answer for each text block of the spec. Files without text (binary, link, submodule) and excluded files are listed with their reason.

When an agent cannot read even one line, the run stops, names the lines and stays on disk. To continue a stopped or interrupted run, make the same request again or give its run path, also in a new session. This works from the first stored lane reply until the run has its report. A changed target, other options or a changed spec file start a new run.

Without a transcript (serial mode, other hosts) the report says `coverage claimed, not verified`, and its verdict is never `No blocking findings`.

## Spec discovery

The Spec axis needs a statement of what the code should do. The skill collects one itself:

- PR or MR text, closing issues, and `#N` issues named in commit messages, read with `gh` or `glab`. At most five of these issues are fetched per run.
- Comments on a GitHub issue, when the author is an owner, a member or a collaborator and the comment is not hidden. The skill counts the other comments and all GitLab notes, and reports the number. It does not read comments on a pull request. The comments of all issues together take at most 64 KB: the longest thread loses its oldest comments first, and they are counted too.
- Issues in other repositories, written as `owner/repo#N` or as a GitHub or GitLab issue URL. The skill fetches at most five per run, read-only, with `gh` or `glab`. It reads `owner/repo#N` on the host of the reviewed repository; an issue on another host needs its URL. It cannot fetch from Jira, Linear or other trackers.
- `bd` tickets named `<repo-dir>-xyz` in commit messages, five at most, when `bd` is installed and the repository has `.beads/`. `<repo-dir>` is the folder of the main checkout, also in a linked worktree. The skill reads the title, the description and the acceptance criteria. A `repo` or `path` target reads the last 30 commits for them.
- Files under `docs/`, `specs/` or `.scratch/`, five at most. Their names must match the branch or, for a `path` target, the reviewed paths. A `repo` target takes files there whatever their name. A `path` target never uses a file under review as its own spec.
- Decision records: every prose file under an `adr`, `adrs`, `decisions`, `architecture-decisions` or `architecture-decision-records` directory, at any depth. `inputs/spec.md` lists every record by path, title, size (`over 4M` for a record the file cap leaves unread) and why it matched. It never pastes them: the Spec lane reads the ones it needs from the repository.
- When nothing is found, or only decision records, a haiku subagent (`spec-finder`) searches the tracked prose files by content and names spec files or directories. The script keeps tracked files only, and none of the subagent's text reaches the lanes.

All this text is untrusted and reaches the Spec lane inside marked blocks. With no spec found, the report says the Spec axis was skipped.

To name a spec yourself, give its path in your request; it must be inside the repository. To judge a change against a review procedure that lives outside the repository, add `--rubric PATH` (repeatable). The file is copied into the run as untrusted conventions for the Standards lane, with its path and sha256 in the ledger.

## Plugin settings

In Claude Code, reopen the settings with `/plugin configure review-code@<marketplace>`. An empty setting means the tier's value.

Claude Code 2.1.304 passes a number outside `min` and `max`, or a string outside `options`, to the skill text unchanged when it is set in settings; `plan.py` then refuses the run with `bad-config`. `CLAUDE_CODE_SUBAGENT_MODEL_FORCE=1` and `CLAUDE_CODE_EFFORT_LEVEL` disable the per-lane model and effort values. The report says so when the plugin can see them.

- `default_tier`: tier used without a tier flag.
- `finder_model`, `finder_effort`: model (an alias or a full model ID) and effort for the finder lanes.
- `standards_model`, `standards_effort`: model and effort for the Standards lane only; empty means `haiku` and `high` in every tier. The Standards lane never reports Blocking, and its findings still go through a verifier. A smaller model there therefore costs recall on convention and lean-code findings, not precision. Nobody has measured that recall. The report flags a Standards model equal to the verifier's.
- `verifier_model`, `verifier_effort`: the same for the verifiers.
- `max_packs` (1 to 9): cap per run.
- `agent_prefix`: plugin whose agents run the lanes (`<prefix>:finder`, `standards`, `spec`, `sota`, `verifier`, `spec-verifier`, `fixer`); default `review-code`. Lowercase letters, digits and hyphens, at most 64. `spec-finder` always comes from this plugin.
- `nav_hint`: one line (at most 300 characters, `${` removed) added to each lane's input as `Navigation preference: ...`. The lanes treat it as a preference; it never widens their `tools:` list.

### Own agents (custom navigation tools)

Own agents work in Claude Code only.

1. Copy `skills/review-code/agents/*.md` into the `agents/` folder of your own plugin, for example `mycorp-review-agents`.
2. Edit the `tools:` lines to your MCP servers, or delete the MCP entries.
3. Set `agent_prefix=mycorp-review-agents`.

Both plugins must be installed. The agents of a second plugin resolve as `<plugin>:<agent>` (observed on Claude Code 2.1.304). The package allowlist test guards only the shipped files. In a copy, give no agent native Bash or Write, give web tools only to `sota`, and give native Edit only to the fixer.

## Serial mode

The main thread reviews the Defects and Standards inputs itself and scores all candidates in one batch when:

- no tool starts a subagent, by any name;
- an Agent call fails with a nesting-depth error;
- you pass `--serial`.

Nothing else switches to serial mode. The switch discards the lane results.

The report says `mode: serial` and lists what is lost: the independent verifier (so nothing is Blocking), lane isolation, the Spec axis, the SOTA lane and reproduction. Nothing is verified in serial mode, so `--comment` ends in `nothing-to-post` and `--fix` in `nothing-to-fix`; review again in parallel mode to post or fix. The main thread reads the target code itself and is told to act on nothing it reads. That is an instruction, not a sandbox (Known limits in `skills/review-code/references/untrusted-input.md`).

Any other failed or refused Agent call is retried once on its own; a call that you denied is reported, not retried. After a concurrent-limit error the wave is halved (minimum 1). Finished lanes are kept. A lane call that still has no reply is recorded as such, so that its lines go to smaller calls.

## Output

The default is a terminal report. `--json` prints the schema v3 review document, and `--sarif` prints SARIF 2.1.0. The `skills/review-code/scripts/report.py` module docstring documents the schema.

Each render writes the whole report to `report.txt`, `report.json` or `report.sarif` in the run directory and prints it when it is at most 25000 characters (the text report then adds its file path). Of a longer text report it prints the header, section heads and finding titles, cut at that size, and the path. For longer JSON or SARIF it prints one status line with `report` (the path), `verdict`, `findings` and `not_run`. In headless runs, redirect stdout to keep a short report and read the file for a long one.

The text and JSON reports list unverifiable items; SARIF has no results for them. Hidden text, such as an HTML comment, is removed from the prose that the skill copies for the lanes when its end is certain. When its end is uncertain it stays, and every format names it as possibly hidden, with its file and lines. Files that the lanes read in place are not stripped.

## Posting

`--comment` on a PR or MR target posts the verified findings as one `COMMENT` review, never an approval or a request for changes. The skill first prints the exact payload and a digest and asks; only "Post as COMMENT" posts. In a headless run the skill's scripts never post. Headless `claude -p --comment` on a PR is unsupported: besides never posting, the two runs tried did not reach `post.py build`, because the approval prompt on the lane-ingest command is intermittent (review-code-02a.18). Use an interactive session.

At most 32 findings become inline comments. The review body holds the rest and every finding outside the diff. Re-posting skips the findings you already posted and adds a `**Prior:**` line that counts the earlier ones as open, fixed, outdated or unknown. Secrets matching eleven regular expressions are redacted (no entropy check). A steered agent's lean-ctx shell can still run `gh` or `git` (Known limits in `skills/review-code/references/untrusted-input.md`).

MR posting is untested against a live GitLab. PR posting was run live against GitHub on two PRs (one review each, hidden markers survived, re-posting refused). Flow, markers, refusals and limits: `skills/review-code/references/posting.md`.

## Fix mode

`--fix` applies the verified findings' fixes to committed code of your own, after the report and any post. It stops early for staged, unstaged and working-tree targets. The reviewed commit must be checked out (`head-not-checked-out`), and the working tree must be clean, untracked files included (`dirty-tree`). The skill derives the test command from the ledger's test, config and CI entries and applies nothing when it finds none. A `repo` or `path` target lists its own tests, so a repository with tests always has one.

The skill shows every fix text, its model and effort and the exact test command, and asks once. Only "Apply and run tests" applies anything, and in a headless run the skill's scripts never apply. The test command runs on the untouched tree first, and a red baseline stops the run before any edit. Then one fixer subagent edits one file per finding, the tests run, and the edit stays only if they pass:

- A fix is reverted, and the run goes on with the next entry, when its tests fail (`reverted-tests`), run longer than 540 seconds (`reverted-timeout`) or when it changes more than 60 lines (`reverted-too-large`).
- A scope violation (`reverted-violation`) or an interrupt (`reverted-interrupt`) reverts the fix and stops the run.
- After tampering (`tampered`) the run stops and restores nothing. Check `.git/config` and `git status` by hand.

Findings in test files, fixtures and test-runner config (`pytest.ini`, `tox.ini`, `jest.config.*` and the like) are skipped, because a fix there could weaken the tests. So is `package.json`, `pyproject.toml`, `setup.cfg` or `Makefile` when the test command names it as a word; otherwise those files are fixed like any other config file. A finding on a lockfile, manifest, CI or config file is fixed like any other, but the preview flags it as a protected path and the confirmation names how many there are. The tests and the line cap apply to it too. Nits and the `inferred` findings of `--strict` are never fixed.

`--fix-tests` (with `--fix`) also fixes findings in test files. Fixtures, runner configs, the test command's own script, files a command word names and helpers in a test directory stay protected. The plan labels the findings "test file", the one confirmation states their count, and the post-fix test run still gates each edit. A test file the run does not reach is skipped as `not-covered`. An edit that drops assertion lines or adds a skip marker is reverted (`reverted-weakened`). For a file type with no built-in rule, any removed or changed line reverts the edit, and so does an added line with `skip`, `exit` or `quit`.

The skill's fix scripts never commit, push or install. They bound the scripts, not the agents: a steered agent's lean-ctx shell can still run `gh` or `git` (Known limits in `skills/review-code/references/untrusted-input.md`). Edits to files git ignores, such as `.env` or `node_modules/`, are not checked. Review the result with `git diff` before you commit.

Limit: one fixer call at a time, and the main thread waits for it. The plugin cannot force a foreground subagent: Claude Code starts spawned subagents in the background, and setting `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` makes Claude wait for every subagent. Flow, refusals, outcomes and limits: `skills/review-code/references/fix.md`.

## Reproduction

Reproduction covers your own code only. For a confirmed finding, the skill writes the smallest failing test and shows the exact command and the full test source before it asks to run it. The harness permission prompt follows on top. The test runs in a detached worktree under the run directory, which is removed afterwards. Staged, unstaged and working-tree targets get the reviewed content: the index for `--staged`, else the working tree with its untracked files. The test keeps `PATH`, `LANG`, `LC_ALL` and `TERM`; `HOME` and `TMPDIR` move into the run directory. A run stops after 120 seconds.

A finding can also claim that the change's own test passes without the change. For such a finding the skill asks to run that test on the merge base; if it passes there, the finding counts as reproduced.

Limits: nothing isolates the network or the filesystem (a test can read host files by absolute path). Dependencies are not installed in the fresh worktree, and user-site packages and HOME-based configuration are not visible.

Wire form: lane and verifier replies are JSON arrays of `[key, value]` pairs, never objects. The Claude Code Bash guard denies a here-document body holding a brace followed by a quote, or a backslash-escaped quote, so lanes write `{` as `\u007b` and `"` as `\u0022`. A reproduction test source with a dict literal can still trip that guard; headless runs skip reproduction.

The approval prompt on a here-document body is also intermittent: on 2.1.304 the same code-like body (`if a(b).c() != d:`) ran in 2 of 3 headless probes and asked in 1. No escaping rule therefore makes a headless `--comment` run on a PR reliable, and it can stop at `report.py ingest`.

## Run directory

Each run writes its pinned target, diff, context ledger and lane inputs to a mode 0700 directory under `git rev-parse --git-path review-code` inside the repository's git directory, never into the working tree. When a run in that repository pins a target, it removes run directories last written more than 14 days ago.

When the git directory is read-only, as in the Codex default sandbox, the run directory goes to `review-code-<uid>` in the temp folder (`TMPDIR`, else usually `/tmp`) instead. So do the git objects that the pin and a PR fetch create; they are removed after 14 days without use. That folder must be outside the working tree, and a real directory of your user with no group or other access, or the run stops with `run-dir-unwritable`.

Each run also holds a stripped copy of the checkout-difference files in `tree/`: the files whose checkout copy is not the reviewed content. Every other file is read in place. These files are in the difference:

- in every review, a tracked path behind a linked folder and a tracked link that leads outside the repository;
- for a PR that is not checked out, the files that differ from the checkout;
- for a review of what is checked out, no others, except that a staged review lists the worktree edits on top of the index and its unmerged paths; for example, a changed or untracked path that is a directory, FIFO, socket or oversized file also stays in the difference.

A sharded run copies that set again for each shard under `shards/`.

The skill asks once per run whether the code is your own and records the answer. `--own` and `--external` answer it in advance. Without an answer, as in a headless run, it records `external`. What is untrusted and what the defences do not cover: `skills/review-code/references/untrusted-input.md`.

## What ships

The plugin root is the repository root, so every tracked file ships to installers: `skills/`, `agents/`, `agents-pi/`, `package.json`, `.claude-plugin/`, `.antigravity-plugin/`, `LICENSE`, `NOTICE`, `README.md`, `hooks/`, `docs/` (the `matt-contract.md` and `ccr-contract.md` keep-or-replace contracts, the trigger-prompt record and the decision records in `docs/adr/`), `evals/`, `scripts/`, `tests/`, `.github/` and `.gitignore`.

The GSD planning record under `.planning/`, tooling, agent pointer files (including `.claude/CLAUDE.md`) and third-party reference text are not tracked (see `.gitignore`) and never ship. `scripts/check-package.sh` fails if any of them become tracked.

## Releasing

1. Bump `version` in `.claude-plugin/plugin.json` (semver). Do not set a version in `marketplace.json`.
2. Run `sh scripts/check-package.sh`; it must exit 0.
3. On the primary branch with a clean tree, run `claude plugin tag --dry-run`, then `claude plugin tag --push`.
4. Before the first push to a new remote, audit `git ls-files` for tooling or private files.

## Development

`python3 -m unittest discover -s tests` runs the unit suite.

`sh scripts/check-package.sh` is the package gate. It needs `git`, `jq`, `tar`, `python3` and the `claude` CLI. It checks the tracked state (the index and tracked modifications), never untracked working-tree files. It validates the manifests with `claude plugin validate --strict`, installs the plugin into a throwaway `CLAUDE_CONFIG_DIR`, and checks skill properties, licence files and tracked-file hygiene.

`evals/` holds an optional, paid eval harness (`python3 evals/run.py`, see `evals/README.md`). The unit suite and the package gate never run it.

## Licence

MIT, see `LICENSE`. Upstream attribution (Matt Pocock; Posit, Garrick Aden-Buie and Ziad Hassan for the secondary source) and the owner's licence ruling for the v1.3 additions are in `NOTICE`.
