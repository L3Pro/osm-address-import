# OSM Address Import

**Status: planning and foundation. No OSM production import is approved or implemented.**

Open-source tooling for carefully evaluating and conflating authoritative address datasets with OpenStreetMap (OSM), starting with the U.S. National Address Database (NAD). The goal is trustworthy, reproducible, reviewable address improvements — not maximum upload volume.

## What this project will do

- Profile and normalize a **pinned** authoritative address release and current OSM data.
- Detect already-mapped addresses and duplicates before proposing anything.
- Identify conservative **Class A** building-level address candidates, with reasons and source evidence.
- Produce inspectable QA samples, candidate manifests, and sandbox-only proposed changes.
- Route suitable ambiguous cases to human mappers (potentially via MapRoulette).
- Document community consultation, live-import gates, changeset audits, and stop/revert procedures.

## Current state

The repository provides offline structural validation and a read-only local
OSM comparison for proposed addresses on existing buildings. It is **not an
authorized address importer**. Current OSM revalidation, source-rights proof,
human/community approval and OSM execution are not implemented. See
[Architecture](docs/ARCHITECTURE.md), [Status](docs/STATUS.md), and the open
[issues](https://github.com/L3Pro/osm-address-import/issues).

## Non-negotiable safety rules

1. **Never run unattended imports into production OSM.** Production write paths are out of scope for the current scaffold.
2. Preserve existing tags, geometry, object identities, and OSM history; the initial proposed Class A operation is additive address tags only.
3. Reject ambiguous geometry, conflicting or existing address information, multiple addresses/units, uncertain street assignments, stale versions, or unknown provenance.
4. Each candidate must be explainable and reproducible using pinned inputs and stable reason codes.
5. **No live changes before documented source rights, local community buy-in, OSM import review, and an explicit separate go/no-go decision.**

## Starting points

- [Full master plan and milestones](docs/MASTER_PLAN.md)
- [Architecture and artifact boundaries](docs/ARCHITECTURE.md)
- [Class A candidate contract](docs/CLASS_A_RULES.md)
- [Data-source and license verification](docs/DATA_SOURCES.md)
- [Independent QA and stop conditions](docs/QA_PLAN.md)
- [OSM import proposal template — NOT submitted](docs/IMPORT_PROPOSAL.md)
- [Community review status](docs/COMMUNITY_REVIEW.md)
- [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

## Repository development

### Proposed improvement packages (read only)

An independent contributor can copy the synthetic
[`v1 example`](tests/fixtures/osm_improvement_candidate_v1.synthetic.json),
replace its fictional evidence with rights-cleared, reproducible source
references, and validate it without Address Intelligence:

    python -m pip install -r requirements-candidate-package.txt
    PYTHONPATH=src python -m osm_address_import.validate_candidate_package \
      --input tests/fixtures/osm_improvement_candidate_v1.synthetic.json \
      --output /tmp/candidate-validation.json

The [public JSON Schema](schemas/osm_improvement_candidate_v1.schema.json)
defines four proposed operations. The validator reads local files only. Its
report distinguishes structural validity from source-license verification,
current OSM checks, human/community approval, and sandbox validation; those
external checks remain `NOT_VERIFIED`. Every result has
`import_authorized: false`. The CLI writes a report and exits 0 for structurally
valid, 2 for invalid, or 3 for blocked packages. See
[architecture and reason codes](docs/ARCHITECTURE.md#public-improvement-package-v1).

To exercise the complete public read-only path with committed synthetic data:

    PYTHONPATH=src python -m osm_address_import.validate_candidate_package \
      --input tests/fixtures/eligibility_demo_package.synthetic.json \
      --output /tmp/candidate-structure.json
    PYTHONPATH=src python -m osm_address_import.check_candidate_package_osm \
      --package tests/fixtures/eligibility_demo_package.synthetic.json \
      --osm tests/fixtures/synthetic_osm_candidate_check.json \
      --output /tmp/candidate-osm-findings.json

The second command verifies the local OSM file hash and performs independent
checks for `ADD_ADDRESS_TO_EXISTING_BUILDING`. Its output remains review-required
or not implemented, and never authorizes an edit. Use only locally pinned OSM
inputs; the command performs no network request.

The Python code includes a sandbox endpoint guard, an opt-in Osaka API regression harness, and a guarded [seven-city Brazil OSM append](docs/BRAZIL_SEVEN_CITY_APPEND.md) with [versioned per-city audit reports](docs/BRAZIL_REPORT_SCHEMA.md). Run the offline tests without credentials or datasets:

    python -m unittest discover -s tests -v

The local, read-only [OSM Sandbox Console](docs/OSM_SANDBOX_CONSOLE_ARCHITECTURE.md) displays historical geographic inventory and approved audit reports without database or Docker access.
Its [secure deployment runbook](docs/OSM_CONSOLE_SECURE_DEPLOYMENT.md) prepares a separate Cloudflare Access-protected service and keeps external routing behind an operator approval gate.

The Osaka API read-only smoke and opt-in synthetic edit harness is documented in [Osaka API harness](docs/OSAKA_API_HARNESS.md).

No NAD downloads, complete OSM extracts, output address lists, API credentials, or employer-proprietary data belong in this repository. See the [data policy](docs/DATA_SOURCES.md).

## OSM governance

Read the [OSM Import Guidelines](https://wiki.openstreetmap.org/wiki/Import/Guidelines) and [Automated Edits Code of Conduct](https://wiki.openstreetmap.org/wiki/Automated_Edits/Code_of_Conduct) before proposing an import. Publishing this repository is **not** OSM permission to import.

## License

Software source code is distributed under the [MIT License](LICENSE). Source datasets, OSM data, generated results, and third-party materials carry **their own** rights and obligations; they are not relicensed by this repository.
