# Synthetic patient data

`fhir/` holds 20 synthetic patients as FHIR R4 transaction Bundles, one file per patient (`<patient-id>.json`). They were generated with [Synthea](https://github.com/synthetichealth/synthea) and trimmed for the demo. **No real patient data is used anywhere in CareConnect.** Every resource carries the FHIR tag `HTEST` ("test health data", system `http://terminology.hl7.org/CodeSystem/v3-ActReason`).

They are the same patients as in `careconnect-health`, generated with the same Synthea settings. Apart from the DiagnosticReport entries, each bundle is identical to the careconnect-health bundle for the same patient (`scripts/tests/test_labs_pack.py` checks this).

You don't need Synthea or Java to use this data. Regenerate it only if you change the settings.

## What each bundle contains

| Resource | Kept |
|---|---|
| Patient | Official name (Synthea's numeric suffixes removed), gender, birth date, phone, address, medical record number. Other identifiers (SSN, driver's license, passport) and extensions are removed |
| Condition | Active clinical conditions (social findings removed) |
| MedicationRequest | Active prescriptions |
| AllergyIntolerance | All |
| Encounter | The 5 most recent |
| Coverage | Built from the Coverage in the patient's most recent claim |
| DiagnosticReport | Laboratory reports (category `LAB`): the newest report per test, then the 4 newest of those. Only status, test name (`code`), category, subject, encounter (when that encounter is kept) and dates are kept |

### Lab reports carry no values

The DiagnosticReport trim (`trim.diagnostic_reports` in `generation.yaml`) keeps only the fields listed above. Result references (`result`), attached reports (`presentedForm`), conclusions, media, performers, identifiers, extensions and narrative are dropped, and no Observations are exported. Nothing in this pack holds a result value.

Two settings shape the story:

- `status_overrides` sets some of the newest reports to `preliminary`, so they show as not ready yet. Only `final` reports count as ready (`steps/2-self-service.yaml`).
- `reviewed_before`: a `final` report issued before this date gets a synthetic reviewer marker, `resultsInterpreter: [{display: Reviewing clinician (synthetic)}]`, with no Practitioner reference. Module 08 reports such a report as reviewed. Newer final reports count as not yet reviewed.

Patient Murphy has no lab reports. The persona has one reviewed and one not-yet-reviewed result.

References to practitioners, organizations and locations are removed because those resources aren't exported. Synthea's US Core profile claims (`meta.profile`) are removed too. Entries use `PUT <Type>/<id>`, so loading a bundle twice is safe.

The demo persona and the duplicate-match patient are set in `../organization.yaml`.

## Regenerate

Requires Java 17 and about 200 MB for the Synthea jar (cached in `~/.cache/careconnect/`).

```bash
PATH=/path/to/java17/bin:$PATH uv run scripts/build_synthetic_data.py generate --pack careconnect-labs
```

This downloads the pinned Synthea release, checks its SHA-256, runs it with the seeds, reference date and end date in `generation.yaml`, and rebuilds `fhir/`. To post-process an existing Synthea output folder instead:

```bash
uv run scripts/build_synthetic_data.py build --pack careconnect-labs --raw /path/to/synthea/output/fhir
```
