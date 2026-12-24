# Release checklist

## Technical checks

- [ ] Run Ruff, strict Mypy, and all tests on Python 3.11, 3.12, and 3.13.
- [ ] Run the VRPB/BKS audit against the locally acquired dataset.
- [ ] Run a fresh Dryad extraction to a new temporary directory and verify its extraction manifest.
- [ ] Run the 33-instance PyVRP benchmark and independently validate all outputs.
- [ ] Run lifecycle simulation and scenario experiments with documented inputs.
- [ ] Build a wheel and install it into a clean target directory; verify CLI, parser, and solver imports.
- [ ] Back up and reopen persistent SQLite lifecycle and inventory ledgers.
- [ ] Confirm `__version__`, package metadata, changelog, and Git tag agree.

## Legal and data checks

- [ ] Select and add a software license before describing the repository as open source or granting reuse rights.
- [ ] Resolve the documented Dryad item-level rights discrepancy before redistributing raw or restricted derived data.
- [ ] Keep raw Dryad files, credentials, tokens, local databases, and generated reports out of Git unless a specific file is reviewed and approved for publication.

## Operational deployment boundary

This release is a local Python package/CLI. It does not include a hosted API, authentication, multi-tenant access control, deployment orchestration, monitoring service, or a disaster-recovery service. Those are separate product requirements, not implied by the package's technical release status.
