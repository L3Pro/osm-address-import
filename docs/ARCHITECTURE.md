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

### Shared normalization and local OSM comparison

[`address_normalization.py`](../src/osm_address_import/address_normalization.py)
preserves original values and the merged v1 package duplicate key. Full street
labels are compared conservatively: case/whitespace differences can be exact,
documented direction/suffix/unit-type equivalence applies only to separately
parsed fields, and possible abbreviation or punctuation equivalence in a full
street is `UNCERTAIN`. Leading-zero house numbers and distinct unit IDs remain
distinct. The [synthetic edge fixtures](../tests/fixtures/address_normalization_policy_v1.synthetic.json)
pin these outcomes. The merged package duplicate key's Unicode case folding
is preserved for compatibility; the new OSM comparison flags such non-ASCII
equivalence as `UNCERTAIN` rather than using it to claim an exact address.
Draft #25's broader historical key is retained unchanged
inside its dry-run matcher, now imported from the shared module. The new
package adapter does not use that broad key to establish address equivalence.
Its local OSM findings require review when the shared comparison is uncertain.

The read-only `check_candidate_package_osm` command takes a validated v1
package and one pinned local OSM XML or Overpass JSON file. It verifies the
OSM file SHA-256 against the package declaration, reuses draft #25's public
OSM parser and multipolygon/missing-member guards, checks the requested OSM
type/ID/version, point association, existing building tags, address-bearing
entrances/nodes and nearby conflicts, and emits deterministic per-candidate
findings. The matcher is called without fabricated locality or point-accuracy
evidence; its legacy classification cannot authorize an edit. The report
includes requested operation, source hashes, raw and normalized address
evidence, OSM identity/version and geometric findings, sorted reason codes,
rule version, and `import_authorized: false`.
Nearby address evidence uses the draft #25 local thresholds: within 2 m of
the target footprint or 4 m of the proposed point. Its association buffer is
4 m and its interior boundary clearance is 3 m. These distances are local
screening rules, not source-position accuracy or OSM completeness proof.

`NO_EDIT_NEEDED` means an exact address is observed in the pinned extract.
`REVIEW_REQUIRED` covers conflicts, ambiguity and source-position/rights
uncertainty. `MISSING_OR_STALE_EVIDENCE` covers missing extracts, hash mismatch,
invalid target geometry or stale target version. `INVALID_EVIDENCE` reflects a
failed package gate. Building-create operations return `NOT_IMPLEMENTED` for
OSM eligibility. The checks prove facts about the **supplied local extract**;
OSM coverage, freshness, source-record integrity, source license/permission,
human/community approval and sandbox replay remain `NOT_VERIFIED`. No status
is import authorization, and no existing OSM tag or geometry is changed.

The CLI writes its structured report before returning an exit code: **0**
when the requested local checks completed (including `REVIEW_REQUIRED`,
`NO_EDIT_NEEDED`, and explicitly unsupported building-create eligibility),
**2** for invalid or blocked package evidence, **3** for missing/stale/invalid
OSM snapshot evidence, and **4** for a failed local comparison. If outcomes
are mixed, package invalidity takes precedence, then comparison failure, then
missing/stale evidence. Argument, missing package-file, or report-write errors
retain ordinary nonzero interpreter behavior. Exit code 0 never grants import
authorization; the report always records `import_authorized: false`.

For eventual community review, a proposal still needs accessible source
release and hash evidence, original record IDs, license and ODbL permission
evidence, reproducible transformation steps, a complete current OSM extract,
human approval bound to the exact proposal, and a public import methodology.
This local report cannot substitute for those gates.

### Disposition of open draft PRs

This reconciliation inspected `main` at `9255fb7`, PR #17 at `9183c164`
and PR #25 at `a6e197ce`. Both drafts have merge conflicts and were compared
without rebasing or merging them.

| Component | Existing draft | Decision | Follow-up |
| --- | --- | --- | --- |
| Pinned synthetic NAD ingestion | #17 | **DEFER** | Its adapter remains on the draft branch; revise it against current main after real R24 schema/rights are settled. |
| Parsed direction/suffix/unit normalization | #17 | **REUSE** | Its conservative component mappings inform the new shared policy; original source strings remain preserved. |
| OSM XML/Overpass multipolygons and missing-member guards | #25 | **REUSE** | `building_conflation.py` and its synthetic tests are incorporated without changing historical decisions. |
| Spatial association, building-level conflicts and duplicate searches | #25 | **REUSE** | The new package adapter consumes its read-only findings and applies a conservative comparison gate. |
| GeoJSON/manual-review exports | #25 | **DEFER** | Useful exporter remains on the draft branch for a separate focused PR. |
| Sandbox target guards and API harness | main | **KEEP** | Reuse after explicit operator approval; this validator does not call them. |
| Building creation, combined building/address eligibility and execution | neither draft | **DEFER** | Separate public, operation-specific validation and governance PRs. |

PRs #17 and #25 remain open drafts and are not merged or closed here. After
this consolidation is reviewed, **revise #17** as a narrow synthetic ingestion
PR, or split its real R24 adapter into a new PR once rights and field mapping
are verified. **Treat #25's parser and matcher as superseded by this branch**
after merge; split its still-useful GeoJSON exporter into a focused follow-up,
then close the conflicting old draft only by maintainer decision. Follow with
current-OSM coverage/freshness checks, independent source-rights verification,
human/community approval, isolated sandbox replay, and a separately authorized
executor/audit PR. Existing OSM tags and geometry must be preserved; no private
score or upstream classification can bypass those gates.
