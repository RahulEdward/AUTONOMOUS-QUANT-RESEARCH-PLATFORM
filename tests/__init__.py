"""Test suite for the Autonomous Quantitative Research Platform.

Organised into four tiers, selected with pytest markers:

* ``unit`` - fast, isolated, no I/O beyond ``tmp_path``. The default tier.
* ``integration`` - several components wired together; may touch disk.
* ``architecture`` - structural invariants of the codebase itself.
* ``performance`` - benchmarks and cost budgets; excluded from the default run.

See ``docs/TESTING_STANDARDS.md`` for what belongs in each tier and why.
"""
