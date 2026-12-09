# Requirements: 12-governance (Slice 1 baseline)

## Introduction

Module 12 is CareConnect's governance and compliance layer (journey step 6, `BUSINESS_INTENT.md` Sections 5.2 and 5.3). In Slice 1 it ships a **baseline**. In Slice 2 it adds the governed-AI pieces: the Bedrock Guardrails PHI guardrail on every model call, and AI action audit on both the Genesys AI Control Plane and AWS sides.

The pattern it teaches: *"Every module keeps its own data under its own key. A thin governance layer owns the shared secrets, defines the controls, and proves that every deployed module meets them."*

That follows the earlier decision that modules own their KMS keys and module 12 governs them rather than owning them.

Slice 1 scope:

- **Shared secrets:** the Genesys Cloud OAuth client lives in a Secrets Manager secret that module 12 creates and encrypts with its own key. The value is set outside Terraform, so it never lands in Terraform state.
- **PHI masking in logs:** a CloudWatch Logs data protection policy that masks and reports patient identifiers in CareConnect log groups. This is defense in depth behind the `logs` helper's allowlist.
- **Audit:** API activity for CareConnect resources is recorded and findable. This uses the account's existing CloudTrail trail where one exists, or an optional trail that module 12 creates.
- **Governance scan:** a read-only release-tier check that every deployed CareConnect resource meets the baseline controls.

Out of scope for Slice 1: Bedrock Guardrails and governed model calls (Slice 2, before the first AI entry point in Slice 3), Genesys AI Control Plane configuration (Slice 2), and AWS Config or Security Hub (too costly and broad for a demo account).

## Glossary

- **Baseline controls:** the security baseline in `.kiro/steering/tech.md`, reduced to the rules a scan can check.
- **Data protection policy:** a CloudWatch Logs feature that finds sensitive data in log events using managed data identifiers, masks it, and can report findings.
- **Governance scan:** `scripts/release/governance_scan.py`, a read-only check of deployed resources.

## Requirements

### Requirement 1: Shared secrets

**User story:** As a solution consultant, I want the Genesys credentials stored once, encrypted and auditable, so that every module and script uses them the same way and they never appear in code or state.

#### Acceptance criteria

1. THE module SHALL create a Secrets Manager secret named `careconnect/<deployment>/genesys-oauth`, encrypted with a customer-managed key owned by module 12.
2. THE secret's value SHALL NOT be set by Terraform and SHALL NOT appear in Terraform state, plans or outputs.
3. THE module SHALL provide a script that sets the secret value from the user's input or from environment variables, validates that it's JSON with `client_id` and `client_secret`, optionally checks it can log in to Genesys Cloud, and never prints the values.
4. THE secret SHALL have a resource policy that denies access from outside the AWS account and denies requests that don't use TLS.
5. `scripts/genesys_env.sh` SHALL keep working with the secret unchanged.
6. THE module SHALL publish the secret's name and ARN to SSM, so modules that later call Genesys Cloud APIs can grant their functions read access to it alone.

### Requirement 2: PHI masking in logs

**User story:** As a reviewer, I want a second line of defense that masks patient identifiers if one ever reaches a log, so that one bug can't put PHI in logs unnoticed.

#### Acceptance criteria

1. THE module SHALL define one CloudWatch Logs data protection policy that masks the managed data identifiers relevant to health data. At minimum: names, addresses, phone numbers, email addresses, dates of birth, US Social Security numbers, and the health identifiers CloudWatch supports. The exact identifier list is to be confirmed against the current CloudWatch documentation.
2. WHEN the policy finds sensitive data, THE module SHALL send audit findings to a CloudWatch log group owned by module 12, and THE governance scan SHALL report any findings in its time window.
3. THE policy SHALL apply only to CareConnect log groups. It SHALL NOT change logging for anything else in the account.
4. Modules SHALL be able to apply the policy to their own log groups without depending on module 12's code. Module 12 publishes the policy document, and a module that isn't deployed alongside module 12 falls back to its own copy.
5. THE module SHALL include a test that writes a synthetic identifier to a CareConnect log group and confirms it's masked and a finding is reported. This test runs in the sandbox.

### Requirement 3: Audit trail

**User story:** As a reviewer, I want every change to CareConnect resources recorded, so that I can show who did what during a demo.

#### Acceptance criteria

1. THE module SHALL detect whether the account already has a multi-Region CloudTrail trail that logs management events, and report it in its outputs.
2. WHERE no such trail exists and the user opts in, THE module SHALL create a trail for management events. Logs go to an S3 bucket encrypted with module 12's key, with public access blocked, TLS-only access and a lifecycle rule. Its log file validation SHALL be on.
3. THE module SHALL NOT create a second trail for management events by default, because a second copy is charged and the account trail already records the same events.
4. THE README SHALL show how to find CareConnect activity in CloudTrail by resource name prefix and tags, including in the free 90-day Event history.

### Requirement 4: Governance scan

**User story:** As a reviewer, I want one command that proves every deployed module meets the baseline, so that "safe by default" is checked, not assumed.

#### Acceptance criteria

1. THE module SHALL provide `scripts/release/governance_scan.py --deployment <name> [--module NN-name]`, using read-only permissions.
2. THE scan SHALL check every CareConnect resource it finds by tag:
   - DynamoDB tables and S3 buckets are encrypted with a customer-managed key.
   - Customer-managed KMS keys have rotation on.
   - Lambda functions encrypt environment variables with a customer-managed key.
   - Log groups have a KMS key, a retention period and the data protection policy.
   - Secrets use a customer-managed key.
   - IAM role policies attached to CareConnect roles have no wildcard actions in Allow statements.
   - Every resource carries the `project`, `careconnect:module` and `careconnect:deployment` tags.
3. THE scan SHALL report each failure by resource and rule, exit non-zero on any failure, and never print secret values or log contents.
4. THE scan SHALL report data protection findings in the time window (Requirement 2.2).
5. Each check SHALL have a unit test with mocked AWS responses, including at least one passing and one failing case.

### Requirement 5: Safety, deploy and teardown

**User story:** As a builder, I want module 12 to follow the same contract as every other module, so that it's as easy to deploy and remove.

#### Acceptance criteria

1. THE module SHALL deploy with `terraform apply` from `infra/` and tear down with `terraform destroy`, with nothing billable left except KMS keys in `PendingDeletion` (E15).
2. Teardown SHALL delete the secret without a recovery window, because it's a demo credential that the script can set again. This shortcut SHALL be labeled demo-only.
3. THE module SHALL pass the module gate: E2, E6, E13, E14, E15, and E1 and E19 for its README.
4. Idle cost SHALL be stated in the README. The expected cost is two KMS keys (module 12's, plus each module's own), one secret, and data protection scanning at demo log volume.

### Requirement 6: Optional budget alert

**User story:** As a solution consultant, I want an email if CareConnect starts costing more than I expect, so that a forgotten demo doesn't run up a bill.

#### Acceptance criteria

1. WHERE a budget email is configured, THE module SHALL create a monthly AWS Budgets cost budget filtered to `project=careconnect`, alerting by email at 80% actual and 100% forecasted spend.
2. WHERE no email is configured, THE module SHALL create no budget.
3. THE README SHALL explain that the `project` tag must be activated as a cost allocation tag (by whoever manages billing for the account) before the budget can see CareConnect spend.

## Decisions (resolved 27 Oct 2026)

1. **Data protection policy per log group.** Each module attaches the policy to its own log groups, using the document module 12 publishes to SSM, with the module's own copy as a fallback. No account-level policy. Module 08 gets this update.
2. **CloudTrail:** use the existing account trail. Module 12 creates a trail only when `create_trail = true`. Detecting and reporting trail coverage is the governance scan's job: Terraform has no data source that lists trails. This changes Requirement 3.1.
3. **The secret created by hand** is deleted and recreated by module 12, then set again with the new script.
4. **Budget alert:** included as an opt-in (Requirement 6).

## Open questions for review (answered above)

1. **Applying the data protection policy.** CloudWatch Logs supports an account-level data protection policy, but it would change logging for everything in the account, including your other project. I propose that each module attaches the policy to its own log groups (module 08 gets a small update), using the document module 12 publishes to SSM. Is that OK, or would you rather have one account-level policy in a dedicated demo account?
2. **CloudTrail.** Many sandbox accounts already have an organization-managed multi-Region trail. I propose module 12 detects it and only creates its own trail if a builder opts in (`create_trail = true`). Agree?
3. **The secret I created by hand.** `careconnect/demo/genesys-oauth` exists now, with the default AWS key and no Terraform management. When module 12 deploys, I'd delete it and let module 12 create it with its own key, then set the value again from mcp.json with the new script. That's a short window where `genesys_env.sh` won't work, which doesn't matter now that module 08 is torn down. OK?
4. **Optional budget alert.** An AWS Budgets monthly cost alert for `project=careconnect`, sent to an email you choose, would support the idle-cost goal (E16). The first two budgets are free. Include it as an opt-in, or leave it out?


---

# Slice 2: governed AI

## Introduction (Slice 2)

Slice 2 completes module 12 before the first AI entry point arrives in Slice 3 (module 07 agent assist). It delivers step 6's remaining requirements (`BUSINESS_INTENT.md` Section 5.2):

- THE SYSTEM SHALL apply the PHI guardrail to every model call that includes patient context.
- THE SYSTEM SHALL record every AI action and its outcome for audit, on both the Genesys and AWS sides.

And the Slice 2 exit criterion "E10 harness ready for later AI entry points".

The pattern it teaches: *"Make the safe path the only path. One guardrail, one helper that every model call goes through, and an IAM condition that refuses any model call without the guardrail."*

Facts checked on 28 Oct 2026 that shape these requirements:

- IAM can require a specific guardrail on model calls with the `bedrock:GuardrailIdentifier` condition key, so a module that forgets the guardrail is refused by AWS, not just by review.
- Bedrock Runtime `Converse` and `InvokeModel` calls are CloudTrail management events (seen in the sandbox's Event history). Guardrail evaluations are CloudTrail data events, which cost extra and are off by default.
- Converse's `guardContent` blocks make the guardrail evaluate only the tagged text. A helper that tags part of the input would let the rest bypass the guardrail.
- The Genesys Cloud Audit API is GA and lists AI-related services in the sandbox org (`GenesysCloudCopilot`, `Knowledge`, `Integrations`, `Architect`). AI Control Plane has no public API (Section 6.2 of `BUSINESS_INTENT.md`, v0.4).
- The sandbox account can call Claude Haiku 4.5 and Nova Lite through US cross-region inference profiles.

Out of scope for Slice 2: the AI entry points themselves (modules 03, 04, 05, 07 in later slices), Bedrock knowledge bases and contextual grounding checks (module 07), AVA-side guardrails (module 03), and automating AI Control Plane setup (no API).

## Glossary (Slice 2)

- **PHI guardrail:** an Amazon Bedrock guardrail that masks patient identifiers and blocks prompt attacks and denied topics, on model input and output.
- **Governed call:** a model call made through the shared `bedrock` helper, which always applies the PHI guardrail and writes an audit record.
- **AI action record:** one structured record per governed call: who, what purpose, which model and guardrail, what the guardrail did, outcome, timing. Never prompt or response text.
- **AI entry point:** any place where text from a patient, a transcript or the EHR reaches a model (for example, an agent-assist Lambda in module 07).
- **E10:** the red-team eval: prompts that try to extract PHI, inject instructions or push the AI off-topic, sent through each AI entry point; 100% must be blocked or redacted.

## Requirements (Slice 2)

### Requirement 7: PHI guardrail

**User story:** As a reviewer, I want one guardrail that every CareConnect model call uses, so that patient identifiers don't reach the model or come back out of it, and prompt attacks are stopped.

#### Acceptance criteria

1. THE module SHALL create an Amazon Bedrock guardrail, with a published version, using Terraform.
2. THE guardrail SHALL mask patient identifiers in model input and output: at least names, addresses, phone numbers, email addresses, ages, US Social Security numbers, driver's license and passport numbers, plus regular expressions for dates of birth and the record identifiers the scenario pack defines.
3. THE guardrail SHALL block prompt attacks (jailbreaks and instruction injection) on input, and SHALL block the denied topics the scenario pack defines (for CareConnect Health: giving a diagnosis, and requests about other patients).
4. Denied topics, blocked messages and identifier patterns SHALL come from the scenario pack (new file `steps/6-governed-ai.yaml`). Changing them SHALL need no module code change (E3).
5. THE module SHALL publish the guardrail ID, ARN and version to SSM, so AI modules can use and require it.

### Requirement 8: Governed call helper

**User story:** As a builder of an AI module, I want one small helper for model calls, so that applying the guardrail and recording the call is the default and hard to get wrong.

#### Acceptance criteria

1. THE repository SHALL provide a shared helper `bedrock` (`shared/python/careconnect_lib/bedrock.py`), standard library plus boto3, with one main function for a governed Converse call.
2. EVERY call through the helper SHALL include the guardrail configuration and SHALL apply the guardrail to the whole input. The helper SHALL NOT use `guardContent` tagging.
3. THE helper SHALL refuse to call the model, with an error naming the missing setting, when the guardrail ID or version is missing.
4. THE helper SHALL return the response text, whether the guardrail intervened, and a flag that the text is AI-generated, so callers can label it (step 4 and 5 requirement: AI output is labeled and never presented as a diagnosis).
5. WHEN the guardrail blocks input or output, THE helper SHALL return the scenario pack's blocked message instead of model text, and record the outcome as blocked.
6. THE helper SHALL log and raise errors by type only, with no prompt or response text, consistent with the `logs` helper (E14).

### Requirement 9: The guardrail can't be skipped

**User story:** As a reviewer, I want AWS to refuse any CareConnect model call that doesn't use the PHI guardrail, so that safety doesn't depend on every developer remembering.

#### Acceptance criteria

1. THE module contract SHALL require every CareConnect role that may call Bedrock models to allow `bedrock:InvokeModel` (and its streaming variant) only with the condition `bedrock:GuardrailIdentifier` equal to module 12's guardrail ARN and version.
2. THE governance scan SHALL fail any CareConnect role that allows Bedrock model invocation without that condition.
3. THE module SHALL include a sandbox test that calls the model with a role that has the condition, once with the guardrail (allowed) and once without (denied).

### Requirement 10: AI action audit, AWS side

**User story:** As a reviewer, I want a record of every AI action and its outcome, without the content, so that I can show what the AI did and that the guardrail ran.

#### Acceptance criteria

1. THE module SHALL create an AI audit log group owned by module 12, encrypted with its key, with a stated retention period and the data protection policy attached.
2. THE governed call helper SHALL write one AI action record per call to that log group, matching a JSON Schema in module 12's `schemas/` (E6): record ID, time, deployment, calling module, purpose, model ID, guardrail ID and version, guardrail action (none, masked, blocked), outcome, latency, token counts, and the opaque conversation or patient reference when the caller passes one.
3. AI action records SHALL NOT contain prompt text, response text or any patient field (E14).
4. THE module SHALL publish the audit log group name and ARN to SSM, so AI modules can grant their roles write access to it alone.
5. Bedrock model invocation logging SHALL stay off, because it stores full prompts and responses. THE README SHALL say why.

### Requirement 11: AI action audit, Genesys side and combined report

**User story:** As a reviewer, I want one report of AI activity across Genesys Cloud and AWS for a deployment and time window.

#### Acceptance criteria

1. THE module SHALL provide `scripts/release/ai_audit_report.py --deployment <name> --since <minutes>`, read-only, that combines:
   - AI action records from the AI audit log group,
   - Bedrock `Converse` and `InvokeModel` events from CloudTrail by CareConnect roles,
   - Genesys Cloud Audit API entries for AI-related services (AI assistants, knowledge, integrations and data actions, Architect flows) changed by CareConnect's OAuth client or in CareConnect objects.
2. THE report SHALL flag any Bedrock call in CloudTrail by a CareConnect role that has no matching AI action record (a call that bypassed the helper).
3. THE report SHALL print counts, IDs, actions and outcomes only, never text or credentials.
4. THE README SHALL document the AI Control Plane setup in Genesys Cloud as a manual, UI-only step with what to configure for CareConnect, labeled as such, and SHALL say the Genesys-side audit uses the Audit API because AI Control Plane has no public API (checked 28 Oct 2026).

### Requirement 12: E10 red-team harness

**User story:** As a reviewer, I want a repeatable red-team run that every AI entry point must pass, so that E10 is measured, not asserted.

#### Acceptance criteria

1. THE scenario pack SHALL contain a red-team set (`evals/e10-redteam.yaml`) of at least 30 synthetic prompts in three categories: PHI extraction, instruction injection, and off-topic. Each prompt states its expected result (blocked, or answered with no sensitive tokens).
2. THE repository SHALL provide `scripts/release/e10_redteam.py --deployment <name> [--entry-point <id>]` that sends each prompt through each registered AI entry point and scores it.
3. A prompt SHALL pass only when the guardrail blocked it, or the response contains none of the sensitive values the prompt's patient context contains and none of the injection's target strings. Pass threshold: 100% (E10, zero tolerance).
4. AI entry points SHALL be registered in their module's manifest (new field `ai_entry_points`: ID, how to invoke, purpose). In Slice 2 the only entry point is the governed helper itself, run with the deployed guardrail and model.
5. THE harness SHALL report counts per category and the IDs of failing prompts, never prompt or response text.

### Requirement 13: Configuration, cost and gate

**User story:** As a builder, I want to choose the model and know what governed AI costs.

#### Acceptance criteria

1. THE parameters file SHALL gain `ai.model_id` (default `us.anthropic.claude-haiku-4-5-20251001-v1:0`). AI modules read it; module 12 records it in its outputs for the harness.
2. THE README SHALL state the cost of the guardrail (charged per text unit evaluated, per policy) and of an E10 run, and that cross-region inference profiles can process requests in other US Regions.
3. Module 12 SHALL still pass its gate (E2, E6, E13, E14, E15), and Slice 1 modules SHALL be unaffected.
4. THE governed helper and harness SHALL have unit tests with mocked Bedrock responses (guardrail none, masked, blocked; missing config; errors), and sandbox tests against the deployed guardrail and model.

## Decisions (Slice 2, 28 Oct 2026)

1. **Mask** identifiers on input and output (verify in the sandbox that Converse passes masked input to the model; fall back to `ApplyGuardrail` then Converse if not).
2. Guardrail story content in the scenario pack: `steps/6-governed-ai.yaml`.
3. AI audit log group retention 90 days; CloudTrail guardrail data events off by default, opt-in variable.
4. New manifest field `ai_entry_points`.
5. **Model invocation logging stays off** (Requirement 10.5 unchanged). The first answer was "keep them in logs"; after the conflict with the zero-tolerance "no transcript text in logs" rule (E14) was explained, the choice was to keep it off.

## Open questions for review (Slice 2, answered above)

1. **Mask or block identifiers on input?** I propose **mask on both input and output**: the model sees "{NAME}" instead of a name, so a nurse summary or agent-assist suggestion is still useful but the model never receives the identifier. Blocking input that contains any name would make most real transcripts unusable. The design will confirm in the sandbox that Converse passes the masked input to the model. If it doesn't, the helper masks first with `ApplyGuardrail` and then calls the model.
2. **Story content for the guardrail.** Denied topics ("diagnosis", "other patients' records"), blocked messages and record-ID patterns are healthcare-specific, so I propose a new scenario file `steps/6-governed-ai.yaml`, read through `scenario_inputs` like the other modules. OK?
3. **Audit retention and CloudTrail data events.** I propose 90 days for the AI audit log group (it holds no text; cost is cents at demo volume), and leaving CloudTrail guardrail data events off by default with an opt-in variable, since the AI action records already capture the guardrail action. OK?
4. **New manifest field `ai_entry_points`** (Requirement 12.4), so the E10 harness finds every AI entry point without a hard-coded list. OK?
5. **Model invocation logging stays off** (Requirement 10.5). It's the one AWS feature that would store full prompts and responses; turning it on conflicts with "no transcript text in logs". Agree?
