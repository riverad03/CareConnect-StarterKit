---
inclusion: always
---

# Healthcare data rules

CareConnect handles health-shaped data. These rules are zero tolerance (evals E8, E10, E14).

- **Synthetic data only.** All patient data comes from the scenario pack (Synthea-generated FHIR). Never add real patient data, and never write code, docs or sample payloads that suggest real PHI is acceptable.
- **No compliance claims.** Don't describe CareConnect as HIPAA compliant. Using real PHI needs BAAs with AWS and Genesys, HIPAA-eligible services and the user's own compliance review. Say this where relevant.
- **No patient data in logs.** Log patient references (opaque IDs), conversation IDs and outcomes. Never log names, dates of birth, phone numbers, addresses, clinical details or transcript text. This includes exception messages and debug logging.
- **Minimum necessary.** Pass downstream systems and delegated agents only the fields they need.
- **Confirm before changing records.** No action that changes an EHR record runs without the patient's explicit confirmation.
- **Always escalate on triage criteria.** When symptoms match triage criteria, route to a person. Never keep the patient in self-service.
- **AI output is not a diagnosis.** Label AI-generated content as AI-generated. Never present it as clinical advice or a diagnosis.
- **Governed model calls.** Every AWS-hosted model call with patient context (Amazon Bedrock) goes through the PHI guardrail. Genesys-hosted models (AVA) use Genesys guardrails configured from the scenario pack, the AI Control Plane, and tools that return only the fields they need. Every AI entry point, on either side, passes E10.
- **Encryption.** Stored patient data uses the customer-managed KMS key.
- **Public test servers.** External FHIR test servers (SMART, HAPI) are shared and public. Send only synthetic data to them.
