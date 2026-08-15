# Contributing

This document describes how to make a change that will be accepted. The
supporting detail lives in
[`docs/DEVELOPMENT_WORKFLOW.md`](docs/DEVELOPMENT_WORKFLOW.md),
[`docs/CODING_STANDARDS.md`](docs/CODING_STANDARDS.md) and
[`docs/TESTING_STANDARDS.md`](docs/TESTING_STANDARDS.md).

---

## Before anything else

```bash
python -m pip install -e ".[dev]"
make hooks
make validate
```

If `make validate` does not print `MODULE 001 COMPLETE`, stop and fix that
first — you cannot tell which failures are yours otherwise.

---

## The six rules

**1. The architecture contract is not negotiable in a hurry.**
`architecture.yaml` declares which layers may import which. If the checker
rejects your import, the usual answer is that the code is in the wrong package.
Occasionally the contract is wrong — and then changing it is a decision that
belongs in review, which is exactly why it is a file rather than a convention.

**2. Nothing lands without tests.**
A bug fix begins with a test that fails for the reported reason. New behaviour
ships with tests for its success path, its failure paths and its boundaries.
A change to behaviour without a change to tests asks the reviewer to take it on
trust.

**3. No placeholders.**
No `TODO`, no `FIXME`, no commented-out code, no `pass`-bodied "later"
functions, no mocks outside tests. These fail the lint gate. Unfinished work
belongs in the roadmap, not in a comment nobody will read.

**4. Write down why.**
The diff shows what changed. Comments, commit bodies and ADRs are for why. A
non-obvious decision without a recorded reason will be undone by someone who
does not know what it was protecting against.

**5. Do not break what is already complete.**
A later module may not require changes to an earlier one. If it appears to,
either the design is wrong or the earlier module has a genuine defect — and the
second case requires a changelog entry, updated documentation, and the earlier
module's tests still passing.

**6. Add to the roadmap freely; never take away from it quietly.**
Creating a module, or splitting one that turned out to hold two subjects, needs
only the ordinary record. **Merging, removing or renumbering a module that is
already complete requires an ADR** stating the reason, the impact, the migration
plan and what stays backward compatible — a changelog line is not enough. And
the module count is never itself a reason: a merge done to keep a round number
produces one package with two unrelated public surfaces. See
[`docs/ARCHITECTURE.md` §6](docs/ARCHITECTURE.md).

---

## Making a change

```bash
git switch -c feature/module-002-ingestion
```

1. Write the failing test.
2. Write the code.
3. `make check` — format, lint, types, architecture, tests.
4. Commit using [Conventional Commits](docs/CODING_STANDARDS.md#13-commit-messages).
5. Open a pull request describing what changed, why, and how you verified it.

CI must be green before review, not during it.

---

## What a reviewer will look at

In this order:

1. **Does it belong where it is?** Layer violations are caught automatically;
   conceptual misplacement is not. A performance statistic living in the engine
   passes the checker and is still in the wrong place.
2. **Are the tests adversarial?** Does anything exercise the failure paths?
3. **Is the reasoning recorded?**
4. **Does it keep earlier modules working, unchanged?**
5. **Is the public surface documented as an operator would need it?**

---

## Documentation

Docstrings are Google-style and mandatory on every public callable. Module
docstrings say what the module is *for* — not a restatement of its name.

Docstring examples are executed by the test suite. If you write one, it must be
correct and self-contained; if it needs a live platform, put it in
`examples/` instead.

Prose documents in `docs/` are updated in the same pull request as the change
they describe. Documentation written later is documentation written never.

---

## Architecture decision records

Open an ADR in [`docs/adr/`](docs/adr/) when a decision:

* constrains future work (a layer, a contract, a format);
* rejects a reasonable alternative;
* would otherwise be re-litigated by the next person to encounter it.

An ADR is **required**, not merely advisable, when a decision merges, removes or
renumbers a module that is already complete. Such a record must state the
reason, the impact, the migration plan and what remains backward compatible.

Copy the numbering and structure of the existing records. State the
alternatives you rejected and why — that is the part that has value later.

---

## Reporting a problem

A useful report includes:

* what you ran, exactly, and the full output;
* `aqrp version` and `aqrp --json doctor`;
* what you expected instead.

For anything touching correctness of results — a suspected look-ahead leak, a
statistic that looks wrong, a reproducibility failure — say so explicitly.
Those are the defects that matter most here, and they are the ones that look
least like bugs.

---

## Security

Do not open a public issue for a security defect. Contact the maintainers
directly.

Never commit a secret, including in an example, a fixture or a comment. A secret
that reached git history is compromised even after the commit is reverted; treat
it as such and rotate it.
