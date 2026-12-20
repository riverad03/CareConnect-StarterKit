# Evidence investigation: architecture as deployed (December 2026)

Module 04's evidence investigation for prior authorization, with the parts of modules 01, 03, 08 and 12 it uses.
Synthetic data only. Demo only, not production ready, not HIPAA compliant as delivered.
Checked against `modules/04-multi-agent/infra/` and `src/investigation/`. The module's own diagram (one per README, from `architecture.mmd`) is in [module 04's README](../../../modules/04-multi-agent/README.md).

## 1. Components

```mermaid
flowchart LR
  %% ---------------- Genesys Cloud
  subgraph G["Genesys Cloud org"]
    direction TB
    PAT(["Patient<br/>web messaging"])
    FD["Module 01 front door<br/>inbound message flow + bot: verify patient"]
    AVA["Module 03 AVA<br/>check_prior_authorization (v2)<br/>get_investigation_result"]
    HO["request_handoff<br/>category prior_auth_review"]
    DA["Data actions (module 04)<br/>check_v2, get_investigation_result"]
    Q[["Queue: CareConnect<br/>Prior Authorization Specialist"]]
    WB["Workbin + worktype<br/>CareConnect evidence review"]
    SPEC(["Prior auth specialist<br/>On Queue"])
    NURSE(["Prior authorization specialist<br/>CareConnect PA Reviewer role<br/>accepts the chat from the queue"])
    WIDGET["Interaction Widget: review panel<br/>web chats in the queue, panel group only"]
    GCE["EventBridge integration<br/>topic customer.end"]
    PAT --> FD --> AVA
    AVA --> DA
    AVA -->|"needs_person = true"| HO --> Q
    WB -->|"routed (worktype default queue)"| Q
    Q --> SPEC
  end

  %% ---------------- AWS: entry and rules (v1 path, unchanged)
  subgraph AWS["Your AWS account (module 04 unless noted)"]
    direction TB
    APIPA["API Gateway HTTP API<br/>/prior-auth, /v2/prior-auth<br/>shared key"]
    BR["Lambda pa-bridge<br/>v1 and v2 routes<br/>fast path when facts are complete"]
    EHR["Module 08 read function<br/>get_coverage_facts_v2<br/>true / false / unknown"]
    PA["AgentCore Runtime (A2A)<br/>prior authorization agent<br/>rules decide"]

    subgraph INVX["Evidence investigation"]
      direction TB
      SFN["Step Functions (Standard)<br/>RECEIVED → … → REVIEW_PENDING → DECIDED<br/>task IDs and states only"]
      ADV["Lambda advance<br/>investigate, validate, verify,<br/>open review, workitem"]
      INV["AgentCore Runtime (HTTP)<br/>investigator: bounded tool loop<br/>caps 14 tools / 10 turns / 45 s / 70k tokens"]
      GW["AgentCore Gateway (MCP)<br/>IAM inbound auth"]
      CON["Lambda connector<br/>4 read tools, scope from stored task"]
      PROV["Provenance checks<br/>scope, version, freshness, hash, offsets"]
      VER["Verifier (optional)<br/>separate governed call, enums only"]
      WAIT["Lambda wait<br/>holds the task token"]
      RAPI["API Gateway + Lambda review<br/>GET /reviews, GET /reviews/{id},<br/>GET /reviews/by-conversation/{id},<br/>POST /reviews/{id}/decision"]
      PANEL["Review panel (S3 + CloudFront, KMS)<br/>React, PKCE sign-in, Send or Copy"]
      CHATEND["Lambda chatend<br/>opens the workitem if the review is still open"]
      LINKS[("Conversation links<br/>CONV#id, TASK#id")]
      RES["Lambda resume<br/>recheck, then unchanged v1 request"]
      EXP["Lambda expire<br/>after review.ttl_hours (72)"]
      RT["Lambda redteam<br/>E10 entry point (test deployments)"]
      DDB[("DynamoDB<br/>tasks, events, reviews,<br/>passage index")]
      S3[("S3 (KMS)<br/>documents, packets, traces,<br/>quarantine, records")]
      DLQ[("SQS dead-letter queue")]
      ALM["CloudWatch alarms (4)<br/>logs, DLQ, executions, errors"]
    end

    subgraph GOV["Module 12 governance"]
      EG["Evidence guardrail<br/>PHI guardrail minus Diagnosis topic"]
      PHI["PHI guardrail<br/>(patient-facing calls)"]
      BED["Amazon Bedrock<br/>Claude Haiku 4.5 (investigation.model_id)"]
      AUD["AI audit log"]
      SEC["Secrets Manager<br/>Genesys OAuth client"]
    end
    SSM[("SSM: module 01 queue_ids")]
  end

  %% ---------------- flows
  DA -->|"HTTPS + key"| APIPA --> BR
  BR -->|"facts"| EHR
  BR -->|"all facts known: A2A"| PA
  PA -->|"explanation"| PHI --> BED
  BR -->|"a needed fact unknown: start"| SFN
  SFN --> ADV
  ADV -->|"invoke"| INV
  INV -->|"MCP tools"| GW --> CON
  CON --> S3
  CON --> DDB
  CON -->|"ApplyGuardrail on passages"| EG
  INV -->|"governed model turns"| EG --> BED
  BED --> AUD
  ADV --> PROV
  ADV --> VER --> EG
  ADV -->|"review, unassigned: it belongs to the queue"| DDB
  ADV -->|"review with no live chat: workitem at once<br/>(fixed words + IDs)"| WB
  BR -->|"link chat to task"| LINKS
  GCE -->|"patient's chat ended: conversation ID only"| CHATEND
  CHATEND --> LINKS
  CHATEND -->|"review still open: workitem"| WB
  Q --> WIDGET --> PANEL
  PANEL -->|"by-conversation, decide: Genesys token"| RAPI
  RAPI -->|"agent on this chat? (caller's own token)"| GCAPI["Genesys Cloud Platform API"]
  PANEL -->|"Send to patient (agent's token), else Copy"| PAT
  ADV -.->|"queue key lookup"| SSM
  ADV -.->|"OAuth"| SEC
  SFN --> WAIT
  NURSE -->|"Genesys sign-in (PKCE), token"| PANEL
  RAPI -->|"SendTaskSuccess"| SFN
  SFN --> RES
  RES -->|"A2A, unchanged v1 request"| PA
  RES -->|"close workitem"| WB
  SFN -->|"timeout"| EXP
  EXP -->|"close workitem"| WB
  SFN -.->|"step failed"| DLQ
  RT -.-> EG
  BR -->|"status, message, needs_person"| DA
```

## 2. What happens to one request

```mermaid
sequenceDiagram
  autonumber
  actor P as Patient
  participant AVA as AVA (module 03)
  participant BR as pa-bridge (v2)
  participant EHR as Module 08
  participant SFN as Step Functions
  participant INV as Investigator (AgentCore)
  participant N as PA reviewer (holds the reviewer role)
  participant PA as PA agent (rules)
  participant Q as PA Specialist queue

  P->>AVA: Does my knee MRI need approval?
  AVA->>BR: check_v2 (patient_ref, procedure)
  BR->>EHR: get_coverage_facts_v2
  alt every needed fact known
    BR->>PA: A2A (plan, procedure, facts)
    PA-->>BR: determination
    BR-->>AVA: status final
  else a needed fact unknown
    BR->>SFN: start task
    BR-->>AVA: pending_review + task_id, needs_person = true
    AVA-->>P: hold message (fixed wording)
    AVA->>Q: request_handoff (prior_auth_review)
    Note over N,Q: the specialist accepts the chat; the review panel opens next to it
    SFN->>INV: investigate one criterion, one patient
    INV-->>SFN: evidence packet (cited passages)
    Note over SFN: provenance checks, optional verifier
    alt evidence found
      SFN->>N: review in the panel (candidate + cited evidence), role and chat participation checked
      N->>SFN: accept / reject / more info / defer
      SFN->>SFN: recheck (subject, plan, rules, evidence, role)
      SFN->>PA: unchanged v1 request with the accepted fact
      PA-->>SFN: determination
      N->>P: Send to patient (fixed wording), or Copy
      Note over SFN,Q: no workitem while the chat is live; if the chat ends with the review still open, the chatend function opens one
    else unknown (nothing found, or a cap)
      SFN->>N: review in the panel (no document evidence)
    end
  end
  Note over SFN: review not answered in 72 h: EXPIRED, never an answer
```

## Notes
- Quarantined packets (a document tried to give instructions) and invalid evidence end `UNRESOLVED` and are never reviewed.
- Accepting a value on an unknown review is recorded as `accepted_without_document_evidence`.
- A prior authorization reviewer (any holder of the reviewer role) decides from the command line (`investigation.reviewer_login`, then `try_it view` / `decide`); the specialist normally decides in the review panel next to the chat (module 04's `web/`, an Interaction Widget). The command line stays for the harness. A workitem is created only for a review with no live chat, or when the chat ends with the review still open.
- Live connectors (`investigation.live_connectors_enabled`) are on in the sandbox: the investigator reaches documents only through the gateway. Off, the same four tools run inside the investigator.
- Who sees, hears, does and can't do what at each step, and what the smoke test and gold set exercise today: [personas.md](personas.md).
