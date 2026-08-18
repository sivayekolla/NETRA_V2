# NETRA-3 — Privacy and DPDP Compliance

Version 1.0 · **Must be completed and signed before FRS is enabled**

---

## 1. Why this document gates the code

`FRS_ENABLED` defaults to `false`, and `/api/v1/frs/*` returns HTTP 503 with
a pointer to this file until it is changed. That is deliberate.

Face recognition in a public space is not a feature you switch on because the
hardware supports it. Under India's **Digital Personal Data Protection Act,
2023**, a facial template is personal data, and processing it without a
lawful basis is a contravention carrying penalties up to ₹250 crore. The
technical capability and the legal authority to use it are separate things,
and the system is built so the second has to be established explicitly.

Crowd analytics — counting, density, flow — do **not** identify anyone and
sit outside this gate. They run by default.

---

## 2. Data inventory

| Data | Personal? | Where | Retention | Basis |
|---|---|---|---|---|
| Video stream | Yes (image of a person) | Edge node only, transient | Not retained by NETRA | Legitimate use — security |
| Event clips (20 s) | Yes | MinIO | 90 days | Legitimate use — security |
| Snapshots | Yes | MinIO | 90 days | Legitimate use |
| Bounding boxes, track ids | No — not linked to identity | Postgres | 90 days | n/a |
| Zone counts, density, flow | No — aggregate | Postgres | 90 days raw, indefinite rolled up | n/a |
| **Face embeddings** | **Yes — biometric** | Qdrant | Until erasure | **Consent** or lawful interest |
| Face subject records | Yes | Postgres | Until erasure | Consent or lawful interest |
| Face match log | Yes | Postgres | 30 days | Audit obligation |
| Gate events | Yes when linked to a subject | Postgres | 1 year | Legitimate use — access control |
| Acoustic clips | Potentially (speech) | MinIO | 90 days | Legitimate use |
| Operator audit log | Yes (staff) | Postgres | 3 years | Legal obligation |

---

## 3. Lawful basis by subject category

| Category | Basis | Requirement |
|---|---|---|
| `staff` | **Consent** | Written consent, `consent_ref` recorded, expiry set. Employment must not be conditional on it — offer a card or PIN alternative. |
| `vip` | **Consent** | As above. |
| `visitor` | **Consent** | Collected at registration, time-limited. |
| `watchlist` | **Legitimate use** (§7 DPDP) or a police/court instrument | Requires a documented authority. Record the instrument reference in `notes`. |

The schema enforces the consent requirement: `SubjectCreate` rejects a
`staff`, `visitor` or `vip` enrolment with no `consent_ref` (HTTP 422). A
watchlist entry does not require one, because its basis is different — but
the authority reference must still be recorded, and that is a procedural
control, not a technical one.

---

## 4. Technical safeguards already implemented

| Safeguard | Where |
|---|---|
| FRS disabled by default | `config.py: frs_enabled = False` |
| Embeddings, not images, leave the edge | `edge/netra_edge/frs.py` |
| Quality gate rejects unusable faces before any probe | `min_face_px`, `min_quality` |
| Watchlist-only search mode | `FRS_WATCHLIST_ONLY=true` — narrows 1:N to the watchlist slice, so staff and visitors are not searched against every passer-by |
| Every probe logged, hit or miss | `frs.identify()` always writes a `face_matches` row |
| Consent expiry blocks gate opening | `gates.open_gate_for_subject()` |
| Deactivated subjects cannot match | `frs.identify()` re-checks `is_active` |
| One-operation erasure | `DELETE /frs/subjects/{id}/biometrics` |
| Biometrics in a separate store | Qdrant — can be wiped without touching the audit trail |
| Enrolment requires supervisor role | `frs_router.py` |
| Every enrolment and erasure audited | `audit()` calls |

### What erasure actually does

`forget_subject()` deletes the vectors from Qdrant and the `face_templates`
rows, and deactivates the subject. It **retains** the `face_subjects` row and
the `face_matches` history.

That is intentional and worth being clear about with a data principal: the
biometric identifier is destroyed and cannot be used to recognise them again,
but the record that a match occurred at a time and place is retained for the
audit period, because deleting it would break the integrity of the security
log. If a principal objects to that retention, the answer is a documented
exception, not a code change.

---

## 5. Obligations checklist

Complete every row before enabling FRS.

### Notice and transparency

- [ ] Signage at **every** entrance in English and the local language,
      stating CCTV is in use, that face recognition is in use, the purpose,
      and who the Data Fiduciary is
- [ ] Signage visible **before** the subject enters the monitored area
- [ ] A privacy notice available on request, naming the retention periods
- [ ] The Data Protection Officer's contact published

### Consent (staff, visitor, VIP)

- [ ] Written consent form drafted and legally reviewed
- [ ] Consent is specific, informed, unconditional and freely given
- [ ] A non-biometric alternative (card or PIN) offered and genuinely usable
- [ ] Withdrawal mechanism documented and tested
- [ ] `consent_ref` points to a retrievable physical or digital record
- [ ] `consent_expires_at` set for every subject

### Watchlist

- [ ] Documented legal authority for each entry
- [ ] Named approver for additions
- [ ] Quarterly review; stale entries removed
- [ ] Operators trained that **a match is a lead, not an identification** —
      no action taken on the match alone

### Rights

- [ ] Access request procedure (what we hold about a principal)
- [ ] Correction procedure
- [ ] Erasure procedure, tested end to end
- [ ] Grievance redressal with a named officer and a response SLA

### Security

- [ ] Qdrant not exposed outside the command tier
- [ ] Backups of biometric data encrypted at rest
- [ ] Access to enrolment restricted to named supervisors
- [ ] Audit log reviewed monthly
- [ ] Breach notification procedure documented (Data Protection Board + affected principals)

### Governance

- [ ] Data Protection Impact Assessment completed
- [ ] Retention periods approved
- [ ] Third-party processors (if any) under contract
- [ ] Annual review scheduled

---

## 6. Accuracy, and what it means operationally

Face recognition has a non-zero false accept and false reject rate. Both
matter, and they matter differently:

- A **false reject** inconveniences a staff member at a gate. Recoverable.
- A **false accept** on a watchlist can result in an innocent person being
  detained. Not recoverable by an apology.

Published research consistently shows error rates vary across demographic
groups, typically worse for women and for darker-skinned subjects. This
system does not correct for that, and no threshold setting eliminates it.

**Therefore:**

1. A watchlist match must **never** be the sole basis for any action against
   a person. SOP-SEC-01 says track and notify, not approach and detain.
2. Measure the false accept rate on a held-out set during commissioning, and
   record the number. Do not tune the threshold by feel.
3. Review matches monthly. A cluster of rejected matches around one
   demographic is a finding that must be escalated, not normalised.

---

## 7. Data minimisation actually applied

Choices made in the build that reduce collection:

- Analytics use **bounding boxes and ground points**, not identity. The crowd
  subsystem never knows who anyone is.
- Only **CAM-03** runs face detection. The other two cameras have no FRS path
  at all — it is not a setting, it is absent from their pipeline.
- Face **embeddings** are transmitted, not crops. An embedding is still
  personal data, but it is not a photograph, and it cannot be shown to a
  human as an identification.
- `FRS_WATCHLIST_ONLY` narrows 1:N search to the watchlist. With it on, a
  member of the public walking past CAM-03 is compared only against the
  watchlist, not against the staff database.
- `FACE_BLUR_IN_ARCHIVE` blurs faces in archived clips.
- Face match records expire at 30 days, shorter than the general clip
  retention.

---

## 8. Sign-off

FRS may not be enabled until all of the following have signed.

| Role | Name | Signature | Date |
|---|---|---|---|
| Data Protection Officer | | | |
| Site security manager | | | |
| Legal reviewer | | | |
| System owner | | | |

**Assessment reference:** ______________
**Review due:** ______________

---

## 9. If in doubt

Leave FRS off. Crowd analytics, acoustic detection, lighting management and
access control all work without it, and they deliver most of the safety
value. Face recognition is the one subsystem here that can harm a person who
has done nothing wrong.
