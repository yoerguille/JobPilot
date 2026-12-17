# JobPilot profile data model

## Phase 1 · Confirmed profile and private drafts

The local app has one confirmed candidate, `CVProfile(pk=1)`. Authentication controls access to the application. Signed-in editors share this confirmed profile. Each editor owns a private draft. Changing the confirmed profile affects all editors.

| Section key | Confirmed source | Contents |
| --- | --- | --- |
| contact | CVProfile | Full name, location, email, phone and professional links |
| professional | CVProfile | Headline and summary |
| experience | CVExperience → CVProfile | Role, company, period and description |
| projects | CVProject → CVProfile | Name, period, problem, personal contribution, technologies and link |
| education | CVEducation → CVProfile | Qualification, institution, period and description |
| skills | CVProfile.skills | One skill per line |
| languages | CVProfile.languages | One language and level per line |
| context | CVProfile.additional_context | Candidate-provided context for assessment, drafting and chat |

Migration 0024 adds `ProfileDraft` without rewriting confirmed records. Its unique owner is a Django user. A draft can exist before a profile does. `sections` holds only changed sections as JSON. Each section contains the raw strings from its allowed form fields. Repeatable sections include management counts, row IDs and deletion flags. Row IDs must match the confirmed collection. Form prefixes are an editor serialization format, never evidence IDs. CSRF tokens, button values and version tokens stay outside the draft.

`baseline` is a SHA-256 digest of the confirmed fields and ordered rows. The edit version combines that digest with the draft update time. Reject stale writes. If the confirmed profile changes under an older draft, keep that draft available for copying or discarding. Never silently merge it into the newer profile.

| Operation | Effect |
| --- | --- |
| Autosave or save draft | Store incomplete input. Leave the confirmed profile, recommendations and AI untouched. |
| Confirm one section | Validate and publish only that section. Keep edits in other sections as a draft against the new baseline. |
| Confirm profile | Validate all pending sections before writing them together. Keep the edits if validation fails. |
| Restore one section or discard all | Remove the selected unconfirmed edits. Leave all confirmed content intact. |
| Confirm professional changes | After commit, reuse the existing opt-in automatic review limit and the matching search snapshot. Contact-only edits other than location do not schedule reviews. |

The editor works with existing rows. It never feeds draft values to `candidate_evidence`, `profile_signals`, the assistant, previews, PDF rendering or saved CV versions. Confirmed contact details remain local when building AI evidence. Location can be used to assess eligibility. Free text can contain personal details, so the interface should explain its uses.

## Phase 2 · CV import and reviewed suggestions

Migration 0025 adds two tables. Existing profiles, drafts, saved versions and reviews are unchanged.

- **ProfileSource** records creator, optional confirmed profile, kind (`cv`), SHA-256 digest of whitespace-normalized text, extraction mode and creation time. Imports are unique by creator, kind and digest. An import can precede the first profile. Confirmation links that editor's staged sources to the profile. Files are parsed in memory or temporary upload storage and discarded after the request. The app stores proposals and excerpts until the creator deletes the import. Deleting the source cascades to its proposals and leaves draft and confirmed data intact.
- **ProfileProposal** records source, section, optional stable row ID, fields, supporting excerpt, original confirmed baseline, state (pending, accepted, rejected or superseded), decision time and accepted fields. Acceptance records the values placed in the draft at that time. A later edit or discard of that draft does not rewrite this historical decision.
- Extraction is local by default. Optional OpenAI extraction uses the professional body with detected contact lines and links filtered out. Unstructured input may contain personal data. Model fields must appear literally in a returned excerpt of the submitted text. This check cannot establish authorship or correct classification. Review is always required.
- Comparisons use the latest confirmed data plus the creator's current draft. An edit version covers the profile, draft and pending proposal IDs. A stale submission must reload. Match jobs by role and employer, education by qualification and institution, and projects by name. Distinguish different known periods. Existing targets are rechecked by ID. Ambiguous matches, deleted rows and manual edits cannot be silently replaced. Skills and languages append distinct lines. The editor validates required fields on confirmation.

## Planned entities and relationships

Introduce the remaining entities with their first consumer. Extend ProfileSource with other kinds, external references and retention metadata as needed. Before supporting separate candidates in one installation, add explicit ownership to CVProfile, reviews, applications, versions and drafts and scope every query to the active candidate. The owner of a draft alone does not isolate a confirmed profile.

### Phase 3 · Competencies and evidence

- **Competency** — normalized name, type, aliases and optional parent competency. Keep technologies, activities, domains and methods distinguishable.
- **ProfileCompetency** — profile, competency, candidate-confirmed scope, practice context, autonomy, last use and confidence in the evidence. Unique per profile and competency. Distinguish study, assisted practice, independent work and operational ownership. These are separate from proficiency claims.
- **Evidence** — profile, source, concrete action, individual contribution, outcome, optional date range, confirmation state, visibility (assessment only or CV eligible) and a stable link to the relevant project, job, course or candidate statement. Use real foreign keys and enforce that linked rows belong to the same profile.
- **CompetencyEvidence** — many-to-many link between profile competencies and evidence, with the specific task supported and any limits. One project can support many skills. One skill can have evidence in multiple projects.
- Preserve original period text. Add optional structured dates with precision (year or month) and an explicit ongoing flag. Do not infer full-time professional experience from study or personal projects. Merge overlapping periods before estimating duration. Missing dates stay unknown.
- The current prompt uses temporary keys such as `projects.1.contribution`. Resolve persisted evidence by database ID. Render short keys only at the model boundary. When a source is edited or deleted, recheck dependent claims and keep historical CV snapshots intact.

### Phase 4 · Guided interview and profile diagnosis

- **ProfileQuestion** — profile, target competency or field, question, trigger, affected posting keys, priority, state and optional snooze time. Track open, answered, skipped and obsolete questions. Deduplicate on the unresolved fact.
- **InterviewAnswer** — question, answer, timestamp and proposal or evidence link. Resume from open questions and support corrections. Prioritize recurring gaps that could change a verdict. A missing field or a skipped question never proves lack of ability.
- Derive section status from evidence and open questions. Avoid arbitrary completeness percentages. Use existing data before asking again.

### Phase 5 · Reuse of offer clarifications

Keep each clarification in its offer review by default. A separate opt-in action can create a proposal referencing the review and posting key. A candidate may confirm, limit, edit or revoke reuse. Distinguish explicit absence from missing evidence. Keep negative information assessment-only and allow later corrections. Chat messages do not automatically become profile facts.

### Phase 6 · Job preferences

- **ProfilePreference** — profile, dimension, typed value, importance (required, preferred or excluded), last confirmation and optional scope. Store roles, sectors, locations, work modes, travel, relocation, availability and learning interests separately from qualifications.
- Represent pay as a numeric range, currency, gross or net basis and period. Preserve unknown terms. Assess preferences separately from professional fit and keep them off the CV by default.

### Phase 7 · Repository analysis

Use a ProfileSource with repository URL, revision and authorized scope. Track proposed evidence by file path and revision. Treat repository contents as untrusted input. Exclude secrets, generated files and unrelated personal data. Confirm the user's contribution before attributing team code. A dependency proves neither ownership nor production experience.

## Cross-phase rules

1. Drafts, unreviewed sources and pending proposals cannot affect rankings, reviews, chat or CV claims.
2. Keep confirmed statements, candidate preferences, technical research and employer requirements separate.
3. Recompute only the consumers affected by a confirmed change. Exclude draft versions and timestamps from fit cache keys.
4. Make provenance and correction visible. Preserve saved CV versions and review snapshots independently of the current profile.
5. Every migration must preserve existing confirmed data. Add tests for ownership, deletion, stale edits, duplicate imports and the boundary between private notes and exportable facts as each feature ships.
