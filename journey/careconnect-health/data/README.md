# Synthetic patient data

`fhir/` holds 20 synthetic patients as FHIR R4 transaction Bundles, one file per patient (`<patient-id>.json`). They were generated with [Synthea](https://github.com/synthetichealth/synthea) and trimmed for the demo. **No real patient data is used anywhere in CareConnect.** Every resource carries the FHIR tag `HTEST` ("test health data", system `http://terminology.hl7.org/CodeSystem/v3-ActReason`).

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

References to practitioners, organizations and locations are removed because those resources aren't exported. Synthea's US Core profile claims (`meta.profile`) are removed too: the trimmed resources no longer meet US Core (for example, MedicationRequest has no `requester`), and AWS HealthLake rejects resources that don't meet a profile they declare. Entries use `PUT <Type>/<id>`, so loading a bundle twice is safe.

The demo persona and the duplicate-match patient are set in `../organization.yaml`.

## Regenerate

Requires Java 17 or later and about 200 MB for the Synthea jar (cached in `~/.cache/careconnect/`).

```bash
uv run scripts/build_synthetic_data.py generate --pack careconnect-health
```

This downloads the pinned Synthea release, checks its SHA-256, runs it with the seeds in `generation.yaml`, and rebuilds `fhir/`. To post-process an existing Synthea output folder instead:

```bash
uv run scripts/build_synthetic_data.py build --pack careconnect-health --raw /path/to/synthea/output/fhir
```
