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

## Phase 3 · Competencies and evidence

Migration 0026 adds four tables. No examples or proficiency claims are inferred from existing free text.

- **Competency** identifies a normalized name within a type (technology, activity, domain or method). Technology aliases come from the local catalog. A parent relationship is optional.
- **ProfileCompetency** is unique per profile and competency. The profile summary derives its scope, autonomy and latest use from the current examples. This preserves different levels of responsibility in different settings.
- **Evidence** stores the shared candidate's action, contribution, outcome, optional dates and visibility. At most one foreign key selects a saved job, project or education entry. A standalone example is a direct candidate statement. Confirmation snapshots the source label and digest. A changed digest or a deleted source suspends use while retaining the example for review. Pausing also disables it. The editor checks a version of the profile and examples before each write. Confirmation is atomic and independent of private section drafts.
- **CompetencyEvidence** joins the example to each affected profile competency. Each link has its own task, limits, practice (study, assisted, independent or operational ownership), last use and optional confidence in the supporting evidence. The default task is the action of the example. Confidence describes the available support for a statement, never a proficiency rating.

Period text remains intact. Optional structured dates accept YYYY or YYYY-MM and a separate ongoing flag. The summary counts distinct calendar months for ranges with month precision, merging overlaps and respecting earlier last-use dates. An ongoing range can extend through the current month. Partial and missing endpoints do not contribute a duration. These counts can include courses or personal projects and carry no claim about hours worked.

The model boundary resolves linked rows by ID and emits temporary keys such as `projects.1.example.2.1`. Each excerpt keeps its limits and autonomy together with the task. Assessment-only examples support local recommendations, fit and the offer assistant. CV generation filters them out before building the schema. When such examples are present, only employer excerpts and requirement classifications pass from the fit analysis to the CV drafting request. Free-text strategy, rationale and clarification can repeat restricted content. The fact checker receives only eligible citations. Historical snapshots are independent.

## Phase 4 · Guided interview and profile diagnosis

Migration 0027 adds two tables and leaves existing profiles, drafts, examples, saved CVs and assessments intact.

- **ProfileQuestion** belongs to an editor and can precede the first confirmed profile. A unique fact per editor identifies a missing field, a saved row by ID, a technology or an activity. The question records its section, target, optional origin, prompt, trigger, posting keys, priority and update time. An open question can be deferred for seven days or skipped indefinitely. Both can be resumed. Open questions that lose their trigger become obsolete. Answered questions stay in private history.
- **InterviewAnswer** holds one editable response and timestamp per question. Editing is versioned against the question, profile and draft. A field answer can produce an accepted **ProfileProposal** with a private **ProfileSource** of kind `interview`. Only an empty, unchanged target can be staged. Competency answers can prefill the existing evidence form, which requires separate confirmation. The answer links to the resulting evidence. Later corrections to the private text do not rewrite either destination.

The interview refreshes the editor's queue locally on access. Inputs are the confirmed profile, linked examples and the most recent saved assessments for pending applications or results of the last search. Grouped posting URLs count once. Submitted applications are excluded. The local vocabulary maps selected task phrases and technology aliases to facts. Only missing or partial entry gates and core requirements for tasks or technologies contribute posting priority. Each additional distinct posting outweighs the single-posting priority. Entry gates and uncertain verdicts get priority within that tier. Other questions cover incomplete fields and skills without concrete examples.

Each section shows confirmed data, active examples, draft presence and open questions. Missing answers, deferrals and skips carry no negative signal. The interview does not copy offer clarifications, chat text or private answers into candidate evidence, rankings, fit cache keys or CV claims.

## Phase 5 · Reuse of offer clarifications

ClarificationProposal links an editor and the shared profile to the original OfferFitReview and posting key. A saved application groups posting aliases. A new review can carry the same answer forward without creating a new proposal. The original question and answer remain in the review. The proposal keeps the origin label, topic, edited statement, allowed use, confirmation flag and update time. Only the creator can change or withdraw it. An edit token covers the source and proposal revision.

Pending proposals are private. Unknown statements cannot be confirmed. A confirmed absence describes only the stated gap. It never counts as a skill or a CV citation. Confirmed experience may inform recommendations, assessment and chat. CV drafting requires explicit CV permission for reuse. The fit fingerprint depends on the approved statement and its meaning, independently of CV permission. Restricted answers and free-text strategies that can repeat them are excluded from CV drafting. Changing or removing a proposal leaves historical reviews and CV versions intact. Chat messages cannot create proposals.

## Phase 6 · Job preferences

Migration 0029 adds ProfilePreference. Each record links the shared profile and its editor to one dimension, importance (required, preferred or excluded), work mode scope and confirmation time. Within a scope, each dimension has one record per importance. Values in a record are alternatives. Roles, sectors, locations and learning interests use text terms. Work modes, travel, relocation and start conditions use controlled choices. Pay uses decimal bounds, currency, gross or net basis and period. Missing bounds remain open.

The editor explicitly confirms every change. Only the creator may edit or remove a preference. The revision covers the editor, form target and saved preference set. The shared profile exposes confirmed values to all its editors. Opening the page from the profile preserves unfinished section edits in the private draft.

Personal fit is derived locally from the current preferences and advertised conditions at read time. Scope mismatches are skipped. Unknown conditions stay unresolved. Direct conflicts exclude a result from the shortlist. Confirmed preferred matches add two points each, capped at four, after the professional eligibility threshold. The complete search and saved offers remain accessible. Preferences never enter professional evidence, AI requests, cache keys, stored review snapshots or CVs. Saving preferences does not schedule an AI batch.

## Phase 7 · Repository analysis

Migration 0030 extends ProfileSource with a public GitHub URL, immutable commit SHA, authorized relative folder, file count and partial coverage flag. A blank folder represents the whole repository. The digest covers the canonical URL, revision and folder. The existing per-editor source constraint makes a repeat analysis idempotent. Each revision has its own private history.

ProfileProposal stores a controlled task label, question, suggested skill and up to three path and line references per rule. The source supplies the pinned revision. Repository content is untrusted. Never execute it, follow embedded links, save source text or forward it to a model. Commit authors, messages, file excerpts and dependency lists are excluded. Rules look for implementation patterns. A match establishes neither authorship nor operational responsibility.

Only the importing editor can review, dismiss, restore and delete private findings. The example editor checks the proposal revision, profile and current examples. It requires the editor to describe the task, select autonomy and confirm personal contribution. Saving the shared Evidence and recording its link on the proposal are atomic. Normal example visibility, source changes and correction rules apply. Removing an analysis deletes its proposals while preserving confirmed examples. Removing an example clears its reference and permits explicit reconsideration. Unconfirmed findings never enter professional evidence or rankings.

## Future ownership

Before supporting separate candidates in one installation, add explicit ownership to CVProfile, reviews, applications, versions and drafts and scope every query to the active candidate. The owner of a draft alone does not isolate a confirmed profile.

## Cross-phase rules

1. Drafts, unreviewed sources and pending proposals cannot affect rankings, reviews, chat or CV claims.
2. Keep confirmed statements, candidate preferences, technical research and employer requirements separate.
3. Recompute only the consumers affected by a confirmed change. Exclude draft versions and timestamps from fit cache keys.
4. Make provenance and correction visible. Preserve saved CV versions and review snapshots independently of the current profile.
5. Every migration must preserve existing confirmed data. Add tests for ownership, deletion, stale edits, duplicate imports and the boundary between private notes and exportable facts as each feature ships.
