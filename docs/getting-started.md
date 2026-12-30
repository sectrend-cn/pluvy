# Pluvy getting started

This guide is for developers adopting Pluvy. It covers installing the CLI,
configuring a policy for a target repository, running day-to-day checks,
triaging existing findings, and running the gate after every code task.

Pluvy is a read-only, parser-backed engineering policy gate: no run mode modifies, stages,
restores, deletes or rewrites source files, and none of them changes Git configuration.

## Quick start

From the root of the Git repository you want to check:

```sh
uv tool install pluvy
mkdir -p .pluvy
echo '{"version": 2, "include": ["src/*", "tests/*"], "checkers": {}}' > .pluvy/pluvy.json
pluvy --all
```

The output lists one finding per line, then a summary. For a `src/app.py` that declares
`def load(value: Any) -> Any` and a test that calls `load(1)` and then asserts `True`:

```text
src/app.py:4:17: type.annotation: Preserve a concrete contract instead of Any
src/app.py:4:17: type.broad: Do not erase contracts with typing.Any
src/app.py:4:25: type.annotation: Preserve a concrete contract instead of Any
src/app.py:4:25: type.broad: Do not erase contracts with typing.Any
tests/test_app.py:5:5: warning: unused.return: Return value from 'load' is discarded
tests/test_app.py:6:5: test.tautology: Assertion in test_load cannot fail because it restates the same expression or a literal true. Assert an independently produced value or outcome instead.
Diagnostic scope: full_files.
Usage reference scope: 2 files.
Architecture all: 2 files; 6 findings.
```

Each finding reads `path:line:column: rule: message`. A `warning:` prefix before the rule marks a
warning, which never changes the exit code. Python `typing.Any` triggers both `type.annotation` and
`type.broad`, so each position appears twice. The final line summarizes the run mode, audited file
count and total findings. Because error-level findings are present, this run exits `1`—the normal
initial baseline on an existing codebase; see
[First full audit of an existing repository](#first-full-audit-of-an-existing-repository).

If your sources live outside `src/` and `tests/`, update `include`: `--all` exits `2` when `include`
matches no selected source files. After reviewing the initial audit, commit `.pluvy/pluvy.json` and
gate new changes against a base commit such as `pluvy --base origin/main`. The sections below cover
each step in detail.

## Installation

### Prerequisites

- Python 3.12 or later.
- `uv` is recommended for managing an isolated tool environment; see the
  [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/).

### Installation from PyPI

Install the CLI from [PyPI](https://pypi.org/project/pluvy/):

```sh
uv tool install pluvy
```

Without `uv`, install with `pip`:

```sh
python -m pip install pluvy
```

To run once without installing, use `uvx pluvy --all`.

`uv tool install` places `pluvy` in uv's executable directory (`uv tool dir --bin`, typically
`~/.local/bin`); run `uv tool update-shell` if that directory is not yet on your `PATH`. `pip`
installs `pluvy` into the target Python environment's scripts directory. Pass `--force` to
`uv tool install` when replacing an existing uv tool installation of the same name.

### Obtaining the source

The PyPI package ships the CLI only. Sample policies under `examples/` and the agent skill under
`.agents/skills/pluvy/` live in the [GitHub repository](https://github.com/sectrend-cn/pluvy); clone
it when you need them. Below, `/path/to/pluvy` refers to that local checkout. Replace `pluvy` with
`/path/to/pluvy` in either install command to install unreleased changes from source.

### Verification

```sh
pluvy --version
pluvy --help
pluvy --root /path/to/project --all
```

`pluvy --version` (or `-V`) prints the installed `pluvy` version from package metadata and exits
`0` without requiring a mode flag or policy file. `pluvy --help` confirms the installation and
lists the supported flags: `--root` (default `.`), `--config` (default `.pluvy/pluvy.json`),
`--format` (`text` or `json`), `-V, --version`, and one required audit mode from `--all`,
`--staged` or `--base`. The third command audits `/path/to/project`. If that repository
does not have a policy file yet, the command exits `2` and reports the missing file—create the
policy as shown in [Configuration](#configuration) and run the check again.

### Obtaining the skill

Copy `.agents/skills/pluvy/` from a repository checkout into the target project's skills directory.
See [Agent integration](#agent-integration) for supported layouts.

## Configuration

### Establishing a repository policy

Every target repository commits its own `.pluvy/pluvy.json` (resolved relative to `--root` in all
modes). Pluvy has no subcommand that generates or initializes a policy; write and commit the file
directly. The CLI defines only `--all`, `--staged`, `--base`, `--root`, `--config` and `--format`,
plus `-h, --help` and `-V, --version`.

See [Checker configuration](checker-configuration.md) for the top-level `version` field contract.

Derive the policy from the repository's business domains and the objects that own their state and
behavior, not from top-level technical directories. An empty (or omitted) `checkers` object leaves
all 22 checkers enabled with their defaults, which is only a starting point: `owners`, `boundaries`,
`placements` and the object-model `paths` list add no project-specific facts until you fill them in,
while checks such as the default `architecture.dispatch` selectors still run. The example below
gives each core object its own owner, declares single-direction dependencies, and points the
object-model and placement checks at the domain packages:

```json
{
  "version": 2,
  "include": ["src/*", "tests/*"],
  "exclude": [],
  "checkers": {
    "architecture.owner": {
      "owners": [
        {"name": "order aggregate", "paths": ["src/ordering/order.py", "src/ordering/order_state.py"]},
        {"name": "order pricing policy", "paths": ["src/ordering/pricing/*"]},
        {"name": "invoice settlement", "paths": ["src/billing/invoice.py", "src/billing/settlement.py"]},
        {"name": "payment provider adapters", "paths": ["src/billing/providers/*"]},
        {"name": "checkout application service", "paths": ["src/checkout/checkout.py"]},
        {"name": "checkout composition root", "paths": ["src/checkout/main.py"]},
        {"name": "verification", "paths": ["tests/*"]}
      ]
    },
    "architecture.import": {
      "boundaries": [
        {
          "name": "ordering does not depend on billing or checkout",
          "sources": ["src/ordering/*"],
          "forbidden_imports": [
            "billing",
            "billing.*",
            "src.billing",
            "src.billing.*",
            "src/billing/*",
            "checkout",
            "checkout.*",
            "src.checkout",
            "src.checkout.*",
            "src/checkout/*"
          ]
        },
        {
          "name": "domain and application code do not import provider adapters",
          "sources": ["src/ordering/*", "src/checkout/checkout.py", "src/billing/invoice.py", "src/billing/settlement.py"],
          "forbidden_imports": [
            "billing.providers",
            "billing.providers.*",
            "providers",
            "providers.*",
            "src.billing.providers",
            "src.billing.providers.*",
            "src/billing/providers/*"
          ]
        },
        {
          "name": "billing core does not depend on checkout",
          "sources": ["src/billing/invoice.py", "src/billing/settlement.py"],
          "forbidden_imports": [
            "checkout",
            "checkout.*",
            "src.checkout",
            "src.checkout.*",
            "src/checkout/*"
          ]
        }
      ]
    },
    "architecture.object_model": {
      "paths": ["src/ordering/*", "src/billing/*", "src/checkout/*"],
      "exclude": ["src/checkout/main.py"]
    },
    "architecture.structure": {
      "placements": [
        {
          "name": "domain rule modules must live in one of the ordering or billing domain packages",
          "paths": ["src/*_rules.py", "src/*/rules.py"],
          "allowed_paths": ["src/ordering/*", "src/billing/*"]
        },
        {
          "name": "payment modules stay in the provider package",
          "paths": ["src/*_payment*.py"],
          "allowed_paths": ["src/billing/providers/*"]
        }
      ]
    },
    "function_size": {"lines": 40}
  }
}
```

What each decision does:

- `include` / `exclude`: select which files participate in all checks (case-sensitive, `*` spans
  `/`, paths relative to the repository root).
- `owners` under `architecture.owner`: a selected file must match exactly one owner. Split owners
  by business domain and core object, so the owner list reads as the repository's object model. A
  repository-wide `src/*` owner, or one owner per top-level technical directory, hides the
  boundaries this check exists to expose; tests may stay one `verification` owner.
- `boundaries` under `architecture.import`: each entry forbids one dependency direction between
  named source paths and named imports. Keep domain objects independent of application services
  and of external adapter packages, and let composition own the one allowed direction: the checkout
  composition root (`src/checkout/main.py`) is the one place that may import provider adapters,
  while the billing core must not reach back into checkout.
- `architecture.object_model`: top-level functions whose name does not start with `_`, in files
  matching `paths`, are reported and must move their behavior onto objects. List the core domain,
  service and extension implementation paths where behavior must belong to an object. `exclude`
  narrows the same check inside those paths, for example to leave the checkout composition root
  procedural; it does not affect any other checker. Methods, nested functions and underscore
  helpers are not reported.
- `architecture.structure.placements`: a file matching `paths` must also match one of
  `allowed_paths`, so a module type with a fixed owning location is enforced even when code drifts.
  The check only confirms the location; it cannot infer which domain a module belongs to, so this
  placement says domain rule modules must live in one of the ordering or billing domain packages,
  not that a given rule module belongs to `billing`.
- `function_size` / `type.broad.encoding`: tune the readability maxima and declare project
  serializers where justified; both are independent of the architecture decisions above.

The object-model checker is enabled by default, but its `paths` list defaults to an empty list, and
an empty list provides no facts: leaving it unset silently skips the object-model check. Do not rely
on the checker's default enabled state; configure the paths. The same holds for `owners`,
`boundaries` and `placements`: they enforce nothing until configured.

Build up the policy in this order, inspecting the `pluvy --all` output after each step:

1. Set `include` and `exclude` to match the repository's source and test directories.
2. Run `pluvy --all` to establish a baseline. Existing repositories usually exit `1` (see
   [First full audit of an existing repository](#first-full-audit-of-an-existing-repository)); if no
   supported source files match, `--all` exits `2` so you can fix `include` first.
3. Declare `owners` for every selected file, split by domain and core object.
4. Declare single-direction `boundaries` between those owners: domain objects must not import
   application services or adapter implementations.
5. Set `architecture.object_model.paths` to the core domain, service and extension implementation
   paths, so recognized top-level functions there whose name does not start with `_` are reported,
   and list `exclude` globs for files that stay deliberately procedural. An empty `paths` list
   checks nothing.
6. Declare `architecture.structure.placements` for module types whose owning location is fixed, such
   as domain rule modules or external adapters.
7. Tune `function_size` limits or declare project serializers under `type.broad.encoding` where
   justified.

Name directories after the business domain or capability they hold, and modules after the concept,
contract or core object they own, so the directory tree alone shows where behavior belongs. Avoid
technical catch-all buckets and vague role names (`utils`, `helpers`, `common`, `misc`, `manager`,
`handler`, `processor`, `service`, `base`, `core`, `types`, `models`), and keep task, group, phase
and version identifiers out of lasting directory and file names. Test modules follow the module or
behavior they verify.

The [agent policy sample](../.agents/skills/pluvy/references/policy-sample.md) is the preferred
complete starting point and carries the domain-oriented form shown above. The shorter
[sample policy](../examples/.pluvy/pluvy.json) is a minimal syntax illustration only: its
layer-oriented owners are not the recommended way to split responsibilities.

Threshold, exclusion, owner, boundary, placement and object-model path edits are policy changes:
review each one with a full `--all` audit as described next rather than using it to silence findings.

### Discipline for changing the policy

Changing thresholds, exclusions, owners, boundaries, placements, object-model paths or checker
`enabled` flags is an architecture decision, not a way to clear findings. Both the initial policy and every later revision require a
full `--all` audit and human review before commit. While `.pluvy/pluvy.json` has staged changes in
the Git index, `--staged` exits `2` rather than checking staged code against an unreviewed policy.
Once committed, the revised policy takes effect immediately. If a pre-commit hook runs
`pluvy --staged`, commit the reviewed policy change in its own commit and bypass the hook for that
commit only (for example with `git commit --no-verify`).

See [Checker configuration](checker-configuration.md) for all options, per-language coverage and
analysis limits.

## Running

Pass `-V` or `--version` to print the installed `pluvy` version from package metadata and exit `0`;
no mode flag or policy file is required, and missing package metadata fails without a fallback
version string. For an audit, pass exactly one of the three mutually exclusive modes (`--all`,
`--staged` or `--base <commit>`):

- `--all`: audits every working-tree file matched by the policy, **including** Git-ignored files,
  exposing all existing debt.
- `--base <commit>`: compares `<commit>` against the working tree, **including** untracked files
  (new files are audited in full).
- `--staged`: reads only staged index blobs and the staged policy, ignoring unstaged working-tree
  edits.

Canonical commands:

```sh
pluvy --version
pluvy --all
pluvy --staged
pluvy --base <commit>
pluvy --root /path/to/project --all
pluvy --all --format json
```

`--root` defaults to the current directory (and must be the repository root in Git modes);
`--config` defaults to `.pluvy/pluvy.json`. They combine as
`pluvy --root /path/to/project --config .pluvy/pluvy.json --all`.

Exit codes:

| Exit code | Meaning |
|---|---|
| `0` | No error-level findings; warnings do not change the exit code |
| `1` | At least one error-level finding |
| `2` | Configuration, encoding, filesystem or Git failure (including `--staged` while a policy change is staged) |

Change modes (`--base` and `--staged`) parse full file snapshots for cross-reference resolution,
then filter reported findings to **affected definitions and module statements**: editing inside a
function selects the entire function (including decorators and signature), editing a class header
selects the class, editing a module statement selects that statement, pure deletions keep a nearby
line anchor, and untracked files are audited in full. File ownership and placement rules still apply
to every changed file. Reports distinguish `full_files` from `affected_definitions_and_statements`
via `scope`.

Additional runtime rules:

- An empty `--all` run fails as a configuration error (exit `2`), whereas an empty change run
  reports `0` files and exits `0`.
- Syntax errors emit a warning on `stderr` without changing the exit code; enabled rules continue on
  the recovered tree, so results on broken syntax may be incomplete.
- `--format json` outputs `mode`, `scope`, `files`, `usage_files`, `disabled_checkers` and
  `findings` (each with `severity`). Treat the JSON fields as implementation-defined across minor
  upgrades rather than a frozen external schema.
- When `stdout` cannot encode the report, the run exits `2` and prints one
  `Architecture gate error: …` line to `stderr`. Text reports escape control characters in finding
  paths and messages so every diagnostic stays on one line, while `--format json` keeps the
  original field values.

### Troubleshooting

| Output | Cause | What to do |
|---|---|---|
| `Architecture gate error: [Errno 2] No such file or directory: '.../.pluvy/pluvy.json'` | No policy under `--root`, or the command ran from a subdirectory | Add the policy, run from the repository root, or pass `--root` |
| `Architecture gate error: fatal: Needed a single revision` | The `--base` commit does not exist (for example `--base HEAD` before the first commit) | Create an initial commit first, or run `--all` |
| `Architecture gate error: Policy changed in index; review it and run --all before adoption` | `--staged` ran with a staged policy edit | Commit the reviewed policy separately per [Discipline for changing the policy](#discipline-for-changing-the-policy) |
| `Architecture base: 0 files; 0 findings.` with exit `0` | No diff against the chosen base (for example `--base HEAD` after committing task changes) | Not a valid pass: rerun against the parent of the task's first commit |

## Triage

### The three disposition paths

1. **Fix the code first**: a finding indicates a broken contract or boundary, so repairing the code
   is the default response.
2. **Approved next-line suppression (all supported languages)**: Python (`#`) and Go, Java, Rust
   and the JavaScript/TypeScript family (`//`) accept a standalone next-line directive naming one exact
   diagnostic ID and a reason. Use this only when **explicit human approval was granted beforehand**:
   the reason records that approval rather than proving safety, and reviewers must revisit it if the
   code's role changes. Block comments, wildcards, rule lists and missing reasons fail with
   `type.suppression`. Full syntax and rules:
   [Approved next-line diagnostic exceptions](comment-suppressions.md).
3. **Policy revision**: changing thresholds, exclusions or owners requires a standalone `--all`
   audit and architecture review; never weaken the policy to manufacture a passing run.

Full audits (`--all`) also report non-blocking policy liveness warnings anchored at
`.pluvy/pluvy.json:1:1`: `policy.include` (a run-level warning with no checker switch of its
own) and unmatched path patterns in `architecture.owner`, `architecture.import`,
`architecture.structure` and `architecture.object_model`, plus one `type.boundary` warning per
unmatched `third_party_modules` declaration (see the
[`type.boundary` checker](../.agents/skills/pluvy/references/checkers/type.boundary.md)).
Project-custom external semantic declarations that match no selected source syntax emit
`policy.external_semantics` warnings anchored at line 1 of the custom profile file
(`<policy_dir>/external_semantics/<profile-id>.json:1:1`), filtered to declarations with at least
one enabled non-`test.deletion` consumer rule. Unsupported `(language, kind, variant)`
combinations in external semantic profiles are configuration errors rather than warnings and fail
closed with exit code `2` before parsing (see
[External semantic profiles](checker-configuration.md#external-semantic-profiles)).
Architecture violations remain errors; only patterns or declarations that match nothing warn,
and warnings never change the exit code. Fix or remove stale patterns or declarations instead
of suppressing them.

### Debt semantics

`--all` surfaces repository-wide debt, while `--base` scopes findings to definitions and statements
touched by a change; one mode cannot substitute for the other:

- `0`: no error-level findings in this run's scope; warnings may be present.
- `1`: at least one error-level finding in this run's scope; address each finding before completing the task.
- `2`: the gate could not complete (configuration, encoding, filesystem or Git failure); fix the
  configuration or environment error first, then rerun the gate.

### First full audit of an existing repository

On an existing codebase, the first `pluvy --all` run after creating a policy normally exits `1`.
Treat that output as your baseline inventory rather than a tool error:

1. Inspect the findings and fix genuine contract or test defects first.
2. Where findings reflect accepted legacy debt or default limits that do not fit the codebase,
   adjust thresholds, exclusions or owners deliberately, then rerun `--all` and review.
3. Record which findings were fixed, which were accepted via policy configuration, and the review
   decision.

## Per-task gating

Run Pluvy once at the end of every code task—before reporting the work complete—and report the mode,
exit code, error/warning counts and key findings truthfully; the same standard applies to human and
agent changes. The command-selection table (uncommitted edits, task commits, unknown start commit,
and `--staged` scope), binding gate rules, post-run checks and report format are defined in the
[pluvy skill](../.agents/skills/pluvy/SKILL.md). Always check the file count on the summary line
(`Architecture base: N files; M findings.`): `0 files` when code actually changed means the `--base`
commit was chosen too late and does not count as a pass.

## Agent integration

The skill bundle lives under `.agents/skills/pluvy/` in a repository checkout (`SKILL.md` plus
`references/`). Three integration options are supported:

1. **Standard skills directory**: copy `.agents/skills/pluvy/` into the target project's or user's
   skills directory so compatible agents discover and load it automatically.
2. **Agent-specific directory adaptation**: when an agent reads instructions only from its own
   directory, choose copy versus symlink based on where that directory lives:
   - **Inside the repository (`--root`)**: apart from built-in infrastructure directories such as
     `node_modules` or `.venv`, which are always skipped, a directory symlink is tolerated during
     directory enumeration only if the policy proves no selected file can exist below its path or
     an ancestor. Either no `include` pattern reaches below it or an `exclude` pattern covers every
     descendant (`include: ["src/*", "tests/*"]` or `exclude: [".claude/*"]`). Pluvy never resolves
     the symlink target when deciding scope. Otherwise, including under the default
     `include: ["**"]`, copy the directory and re-copy it when its source updates. Out-of-scope
     directory symlinks never affect `--all` or `--base` enumeration and emit no warning. An
     in-scope directory symlink fails with exit code `2` (`Refusing to traverse symlink directory`)
     and is never skipped or downgraded to a warning. Pruning does not cover direct reads, so
     `--base` still refuses a symlink that Git lists as a selected changed or untracked source.
     Neither `--all` nor `--base` usage traversal consults `.gitignore` ([Running](#running)), so a
     Git-ignored in-scope directory symlink still fails with exit code `2`; `--staged` never walks
     the disk. `--base` walks the disk for usage evidence only when at least one selected changed
     or untracked current source is present (deletions alone do not count) and a registered
     analyzer declares an enabled usage-evidence consumer for a selected source language (for
     built-in analyzers, at least one `unused.*` checker); a `0 files` run skips that walk, and an
     exit-`0` `0 files` report does not
     validate expected changes ([Per-task gating](#per-task-gating)). See the agent integration
     notes for exact pruning rules.
   - **Outside `--root`** (such as a user-level skills directory): a symlink works cleanly and keeps
     a single source of truth.
3. **AGENTS.md pointer snippet**: for agents that read `AGENTS.md`, paste the snippet below into
   that file manually (never auto-rewrite a user's `AGENTS.md`):

```markdown
<!-- pluvy skill pointer -->
When adopting, configuring, or running pluvy, or triaging its findings,
first read `.agents/skills/pluvy/SKILL.md` and follow it.
```

For the general integration paths and limits, see
[agent integration notes](../.agents/skills/pluvy/references/agent-integration.md). Agents reading
the published documentation over HTTP can fetch `/llms.txt` for a structured index, `/llms-full.txt`
for the single-file plain-text corpus, or append `.md` to any documentation URL (for example
`/docs/getting-started.md`).
