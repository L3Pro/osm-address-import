# Technical architecture (planned)

## Components

1. Source adapters: pinned NAD and OSM snapshots with metadata/checksums.
2. Staging & normalization: lossless source retention, standardized comparison fields, explicit rejects.
3. Existing OSM address index: nodes, buildings, entrances, POIs and relevant other OSM address representations.
4. Conflation: spatial and street/duplicate checks; deterministic decision records.
5. QA: stratified samples, reviewer decisions, audit manifest.
6. Sandbox exporter: ADDITIVE tag changes to eligible existing building objects only; diff validation and stale-state checks.
7. Community-governed import: **future and separately authorized**; disabled and unimplemented now.
8. Exception queue: MapRoulette-compatible reviews after mapper testing.

## Data flow

    NAD + provenance ----+
                         +--> normalized staged records --> address index --> Class A / exceptions
    OSM PBF + timestamp -+                                           |
                                                                    v
                                                    independent QA and review manifests
                                                                    |
                                                                    v
                                                       isolated sandbox verification
                                                                    |
                                                                    v
                                                community & release gates (NO auto upload)

## Suggested technologies — not yet locked

Python, PostgreSQL/PostGIS, osmium/PBF tools, pytest, JOSM review, GitHub Actions. Versions and external dependencies should be decided in focused issues with reproducible installation instructions.

## Planned output contracts

- source_manifest.json: input URLs, hashes, schema, timestamp, rights checks
- decisions: stable candidate/reason IDs, evidence and exact processing version
- review_sample.csv: sample selection seed and reviewer outcomes
- proposed_changes.osc: sandbox-only at G3
- sandbox_validation.json: tag/geometry/version identity assertions
- reconciliation.json: future approved pilot ledger with counts and changeset references

Schemas must be documented and tested before any implementation claims production readiness.

## Isolation

The existing separately hosted OSM API sandbox is a historical starting point, **not validated by this repository**. Do not point local tests at live OSM, and do not treat a URL alone as proof of sandbox isolation. Verify endpoint, authentication, independent database and destructive-test rollback during Gate G0.

## Public improvement package v1

The canonical [JSON Schema](../schemas/osm_improvement_candidate_v1.schema.json)
and [synthetic example](../tests/fixtures/osm_improvement_candidate_v1.synthetic.json)
define an evidence-only interface. A contributor does not need Address
Intelligence to construct it. No public importer consumes private Python code,
scores or customer data. `CREATE_BUILDING_WITH_ADDRESS` and
`CREATE_BUILDING_ONLY` require a valid footprint and `building=*` tag; the
former also requires an address point and house number/street. The existing
building operation requires a versioned OSM target and address point/tags,
and proposes additive address tags only. `MANUAL_REVIEW_ONLY` is an exception
record, not an edit. Every package and candidate fixes `import_authorized` to
`false`.

Each edit proposal identifies the source record supplying `BUILDING_GEOMETRY`
and/or `ADDRESS` evidence through `source_refs[].evidence_role`. A combined
building/address proposal needs both roles on distinct source records;
building-only needs geometry evidence, and existing-building address addition
needs address evidence. `source_kind` identifies the dataset, not its role;
new public building sources are allowed. The earlier private *proposed*
contract omitted `evidence_role`. A private producer adopting this public
contract must add these roles to edit proposals; packages lacking them now
receive `INVALID`. No private exporter is required or imported here.

`python -m osm_address_import.validate_candidate_package --input PACKAGE.json
--output REPORT.json` performs offline validation. It checks the version,
schema, ID uniqueness and references, declared source identities and rights,
geometric validity, address completeness, package-internal duplicates,
declared conflicts, target-version inconsistency within the supplied evidence,
and review consistency. Its deterministic report includes the input SHA-256,
package ID, validation version, per-candidate status and sorted reason codes.
`STRUCTURALLY_VALID` means only that these file-level checks passed. `BLOCKED`
means a declared conflict or prohibited/uncleared source right prevents further
eligibility consideration. `INVALID` means a structural or semantic error.
For `CREATE_BUILDING_WITH_ADDRESS`, a supplied address point outside the
footprint or on its boundary is `BLOCKED` for human spatial review. This is a
file-local geometric observation, not independently verified OSM eligibility.
The CLI writes the JSON report before returning exit code **0** for
`STRUCTURALLY_VALID`, **2** for `INVALID`, or **3** for `BLOCKED`. Argument or
filesystem errors use the interpreter's ordinary nonzero failure behavior.
All source-license facts, source records, current OSM state, human identity,
community approval and sandbox results remain `NOT_VERIFIED` regardless of
structural status. A declaration of `cleared` is not independent verification.

Reason codes include `MISSING_REQUIRED_FIELD`, `SCHEMA_INVALID`,
`UNSUPPORTED_SCHEMA_VERSION`, `UNSUPPORTED_OPERATION`, `UNRECOGNIZED_FIELD`,
`IMPORT_AUTHORIZATION_PROHIBITED`, `DUPLICATE_SNAPSHOT_ID`,
`DUPLICATE_CANDIDATE_ID`, `SOURCE_SNAPSHOT_REFERENCE_MISSING`,
`OSM_SNAPSHOT_REFERENCE_MISSING`, `SOURCE_RECORD_REUSED`,
`UNCLOSED_POLYGON_RING`, `INVALID_BUILDING_GEOMETRY`, `ADDRESS_INCOMPLETE`,
`DUPLICATE_PACKAGE_ADDRESS`, `MULTIPLE_PACKAGE_ADDRESSES_FOR_BUILDING`,
`OSM_TARGET_VERSION_MISMATCH`, `DECLARED_CONFLICT_REQUIRES_REVIEW`,
`BUILDING_GEOMETRY_EVIDENCE_MISSING`, `ADDRESS_EVIDENCE_MISSING`,
`GEOMETRY_ADDRESS_EVIDENCE_NOT_INDEPENDENT`,
`ADDRESS_POINT_OUTSIDE_PROPOSED_BUILDING`,
`ADDRESS_POINT_ON_PROPOSED_BUILDING_BOUNDARY`,
`SOURCE_PERMISSION_NOT_CLEARED`, `SOURCE_USAGE_PROHIBITED`,
`SOURCE_USAGE_NOT_CLEARED_FOR_EDIT`,
`SOURCE_REDISTRIBUTION_NOT_CLEARED`, `REVIEW_STATUS_INCONSISTENT`, and
`REVIEW_PROPOSAL_HASH_MISMATCH`. An unknown current OSM version is reported
`NOT_VERIFIED`, never assumed current. Package address identity uses exact
case/whitespace folding of house number, street and unit; punctuation and
abbreviations remain distinct pending a separate public normalization review.
The [synthetic edge fixtures](../tests/fixtures/address_normalization_policy_v1.synthetic.json)
pin this deliberately conservative v1 package key. They do not silently
replace PR #17 or #25's historical decisions.
The review proposal hash is SHA-256 of UTF-8 JSON for all candidate fields
except `review` and `import_authorized`, with sorted keys, compact separators
and Unicode retained (`ensure_ascii=False`). A matching hash binds a decision
to supplied bytes; it does not authenticate the reviewer.

### Reuse assessment for open draft PRs

| Component | Existing draft | Decision | Follow-up |
| --- | --- | --- | --- |
| Pinned synthetic NAD ingestion and conservative parsed normalization | #17 | **KEEP** as a synthetic foundation | Revise for real R24 schema/rights in a separate PR; retain original strings. |
| NAD address identity | #17 parsed components; #25 abbreviation-expanded full street | **REFACTOR** later | Define one public policy with edge fixtures for directions, suffixes, units, punctuation and leading zeros; preserve both drafts' historical outputs until reviewed. |
| OSM XML/Overpass multipolygons, missing-member fail-closed behavior | #25 | **KEEP** | Reuse in later current-OSM eligibility integration, not in this file-only validator. |
| Spatial association, building-level conflicts and duplicate searches | #25 | **KEEP** | Retain independent OSM safety logic; add candidate-package adapter separately after schema review. |
| GeoJSON/manual-review exports | #25 | **KEEP** | Retain review-required status and no execution authorization. |
| Sandbox target guards and API harness | main | **KEEP** | Reuse after explicit operator approval; this validator does not call them. |
| Building creation, combined building/address eligibility and execution | neither draft | **DEFER** | Separate public, operation-specific validation and governance PRs. |

PRs #17 and #25 remain open drafts; this change neither merges nor closes
them. **Revise #17** to state its synthetic-only scope and split the real R24
adapter into a follow-up PR. **Revise #25** only for clear dry-run wording and
keep its matcher behavior stable; put package adaptation in a separate PR.
Neither draft is superseded or recommended for closure here. Recommended
sequence: review #17 as synthetic ingestion; review #25's
read-only safety checks; settle public normalization in fixtures; add a
package-to-eligibility adapter with independently fetched current OSM,
duplicate/geometry/tag checks and independently verified source rights;
then add exact-proposal human approval, community consultation, isolated
sandbox replay and changeset/rollback audit before any separately authorized
executor. Existing OSM geometry, tags and address values must be preserved;
no candidate confidence score can bypass those gates.
