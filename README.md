# ParadoxModMerger — Phase 1

EU4-first, definition-level priority merging. Target interpreter: Python 3.15.
Runtime dependencies: standard library only. Nothing here executes game scripts.

## Install / run

Replace `src/paradoxmodmerger/`, `tests/test_eu4merge.py`, `pyproject.toml`, and
`.python-version` with this package's versions. The old tests import `eu4merge`,
which is not your repository's package name; the replacement tests fix that.
Do not leave the old test file alongside the replacement suite.

The distribution name remains `eu4-modmerge`; the import package is
`paradoxmodmerger`. Both console commands point to the correct package.

```powershell
python -m pip install -e .
eu4merge "D:\Mods\LowPriority" "D:\Mods\HighPriority" -o "D:\Mods\Unified" --name "My Pack" --strict-parse
# equivalent:
python -m paradoxmodmerger "D:\Mods\LowPriority" "D:\Mods\HighPriority" -o "D:\Mods\Unified"
```

Without installation, in PowerShell:

```powershell
$env:PYTHONPATH = "src"
python -m paradoxmodmerger "D:\Mods\A" "D:\Mods\B" -o "D:\Mods\Unified"
```

If using uv, regenerate its lockfile after replacing the project metadata. The
old repository lockfile is not included because this environment cannot resolve
and verify a Python 3.15 environment.

## Priority contract

Inputs are LOWEST to HIGHEST priority. This is the merger's explicit policy, not
an assertion that EU4 follows launcher-list order or identical rules in every folder.

- Distinct supported definitions from files with the same relative path are retained.
- When the same definition ID occurs more than once, the highest-priority mod wins.
- That winner is selected globally, even when definitions use different filenames.
- The entire winning definition is retained, not a combination of its fields.
- Same-mod ties use filename order, then source order, with a warning.
- Identifier spelling/case is preserved. `--ignore-id-case` requests case-insensitive
  matching. Event numeric suffixes are compared without leading zeroes.
- Physical file paths are matched case-insensitively. Case-only duplicates inside
  one source mod fail instead of being silently dropped.

This is a compatibility-oriented union, not exact reproduction of whole-file engine
replacement: it deliberately keeps distinct lower-priority definitions even when a
higher-priority mod supplies another version of their file. Without a verified common
baseline, omitted definitions are NOT interpreted as intentional deletions. Use
`replace_path` for explicit folder suppression; three-way deletion semantics are later work.

## Registered profiles

| Content | Selection unit |
|---|---|
| `events/*.txt` | Country/province event, identified by `id` |
| `decisions/*.txt` | Decision below country/province decision wrappers |
| `missions/*.txt` | Whole mission series; duplicate mission IDs across surviving series are pruned by priority |
| `interface/*.gui` | Whole named top-level GUI window/container, not individual widget fields |
| `interface/*.gfx` | Named top-level sprite definition |
| `localisation/*.yml` | Language plus exact key |
| Registered `common/<category>/*.txt` | Whole root definition, or explicit named-declaration rule |

See `profiles.ROOT_CATEGORIES` for the registry. Categories are opt-in: it would be
incorrect to interpret every common file as global named definitions. For example,
`common/countries` and `common/units` contain file-bound data and intentionally use
whole-file handling. Known named declarations such as `custom_button` use their
inner `name` even when there is only one declaration in each file.

For unknown formats, binary assets, unsupported syntax, history files and other
file-bound content, the highest-priority whole file wins. Different history filenames
for one entity are resolved as a whole-file alias group, with a warning. Vanilla
history aliases are not inspected, so test those cases in game.

Lua defines in different files retain their filenames and receive a warning: this
version does not execute Lua, change chunk order or claim semantic define resolution.
This remains an explicit boundary; later policies can address that category separately.

## Context and preservation

Unchanged files (including encodings, BOMs, binary assets, whitespace and comments)
are copied byte-for-byte. Changed definitions are sliced from original source, not
pretty-printed or macro-expanded. Statement order and repeated keys within a selected
definition remain intact. Compatible script encodings are preserved; mixed characters
that cannot fit the target codepage cause an upgrade to UTF-8 BOM. Localisation that is
rewritten uses UTF-8 BOM. Top-level formatting/comments outside selected definitions
can be normalized when multiple versions are combined.

Event namespaces are retained. Compatible file constants are emitted together. When
same-path files have conflicting file-local constant contexts, the original output
path plus deterministic `_pmm_...` companion files preserve those contexts. They are
still one merged mod. No constants, event IDs, widget IDs or quoted strings are blindly
renamed. Filename-sensitive categories are not eligible for this partitioning.

A losing definition is removed from its old script file; even an emptied script remains
at that path to shadow the original vanilla file instead of accidentally exposing it.
`replace_path` masks are retained in the final descriptor. Within the tool's requested
priority model, a mask suppresses earlier source layers, never the declaring mod or
later layers. Source-mod dependencies are checked for missing/inconsistent order but
never used to silently rearrange the requested order; they are not emitted as dependencies
on the bundled originals.

## Controls

- `--mode priority` (default): resolve supported collisions.
- `--mode check`: diagnostic mode; conflicting files/definitions block output.
- `--strict-parse`: fail on malformed/unsupported registered files instead of warning
  and choosing their highest-priority whole file. Recommended for initial testing.
- `--dry-run`: plan only. No mod is written.
- `--report FILE`: write the complete JSON analysis report outside the source/output dirs.
  This explicit report is written even during a dry run.
- `--force`: rebuild only an output marked by this tool. Complete staging and rollback
  protect the previous build from failed copies or renames.
- `--name` and `--supported-version`: descriptor values; the existing version default
  remains `1.37.*` and is a user setting, not a claim about the newest EU4 release.

Exit codes: 0 successful analysis/build; 1 unresolved check-mode errors; 2 input/I/O errors.

After building, copy the output registration `.mod` file to the actual EU4 user-data
`mod` folder. Keep the output directory at the absolute path recorded in that file.
Enable only the merged package, not its bundled source mods as well.

## Reports and safety

`merge_report.json` records configuration, selected definitions, source locations,
resolution rules, discarded candidates, folder masking, context partitions and warnings.
`merge_provenance.json` records all contributing files for each generated output and its
SHA-256. Untouched copies are checked against the analyzed source digest before commit.
Input/output/report overlap, unsafe paths and symlinked content are rejected. No source
mod or GitHub repository is written to. A successful `--force` replaces the entire marked
output: keep unrelated files elsewhere.

## Architecture for later semantics

```
profiles.py   syntax -> Definition/Identity, source context, explicit EU4 coverage
policy.py     DefinitionPolicy -> Selection (winner, contributors, optional new body)
analysis.py   source layers, global identity index, resolution orchestration
render.py     source slices -> merged artifacts, context-safe partitioning
build.py      artifact verification, descriptors, reports, transactional output
```

The policy seam is injectable: `merge(config, policy=...)`. An optional
`prepare(ResolutionContext)` hook receives the complete read-only definition index once,
so a semantic resolver can batch reference/rule analysis instead of starting CWTools per
file or per definition. Context source documents/ASTs must be treated as read-only.
A later CWTools-backed
semantic policy can supply identity/type/reference facts or a selected replacement body
without putting precedence decisions into the parser or file writer. Phase 1 uses only
whole-definition priority; no additive/min/max guesses, Boolean normalization, coordinate
arithmetic, or three-way merging is claimed. New semantic output will need corresponding
validation and context rules; the extension seam is not itself a semantic validator.

## Tests / example

```powershell
python -m unittest discover -s tests -v
$env:PYTHONPATH = "src"
python -m paradoxmodmerger examples/A examples/B -o example_output --strict-parse
```

Tests are synthetic and do not execute EU4. See `TEST_RESULTS.md` for the actual
interpreter used, results and smoke-test scope. Python 3.15 is the packaging target;
the available execution environment is Python 3.12, so no Python 3.15 run is claimed.
