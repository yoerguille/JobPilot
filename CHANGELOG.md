# Changelog

## Unreleased

- Add private general and technical mock interviews for applications. Practice locally with five tailored questions, a timer, saved answers, optional OpenAI feedback and a printable review.

- Keep each CV preference label with its selector and adapt the grid to the space available beside the PDF preview.

- Plan CVs around the vacancy, consolidate duplicate profile entries for drafting, develop stronger contributions and review coverage and repetition. Add optional draft-specific examples.
- Add three PDF templates with adaptive pagination, project links and grouped skills. Preview the actual PDF and save section visibility, focus and length with each version.

- Keep the offer chat within the available width when job titles are long and clear of the desktop sidebar in short windows.

- Guide candidates through a numbered overview, fit and CV flow. Keep the offer assistant in a floating conversation with a local greeting, available even before assessment without sending profile evidence.

- Share the compact overview across search results, recommendations and applications. Keep the full posting collapsed and show the latest fit, work eligibility and original links at a glance.

- Simplify saved and submitted application details with a compact overview, contextual actions and expandable descriptions and status history. Group board and list filters and collapse status editors until needed.

- Show an accessible, motion-aware loading indicator during manual fit reviews and CV adaptation, prevent duplicate submissions and reassure users during longer waits.

- Redesign the Django workspace with a dashboard, responsive navigation, searchable job and CV lists, application board, tabbed job and profile views, explicit interview privacy choices and live CV previews. Search now lives at `/explorar/`. Existing root search filters and submissions still work.

- Add a standalone Spanish UX prototype in `docs/prototype/index.html` with fictional job search, fit, CV, application and profile workflows. Open the file directly in a browser to try the demo without connecting to Django or external services.

- Review public GitHub projects from the profile. Inspect a chosen folder locally, trace suggested tasks to a specific revision and line, and confirm personal contributions before using them as competency examples.

- Add job preferences and a separate, local personal fit assessment for search results and saved postings. Explain conflicts and missing conditions, and use confirmed preferences to refine recommendations without changing professional assessments or CVs.

- Review offer clarifications from the profile or fit result. Save private proposals, confirm specific statements for assessment or CV use, correct them and withdraw reuse while keeping the original answer. Explicit gaps stay out of CV drafting.

- Add a local guided profile interview with section diagnosis, questions prioritized by recurring gaps in saved assessments, private answer history, seven-day deferral and explicit review before adding answers to drafts or competency examples.

- Add confirmed competency examples linked to jobs, projects, education or personal statements. Track autonomy, limits and dates per skill, flag changed sources for review, and keep assessment-only examples out of AI CV drafts.

- Import text PDFs, DOCX, UTF-8 files or pasted CVs into a private review. Compare supported suggestions with the current profile, preserve manual edits and add selected changes to a draft before confirmation. Offer optional OpenAI extraction.

- Organize the profile into eight editable sections with private SQLite drafts, automatic recovery, separate or combined confirmation and stale edit protection. Show project contributions and languages in the profile preview. Document the data model for later phases.

- Weigh entry requirements separately from work learned on the job. Align verdicts and explanations with evidenced gaps in core work and keep optional tasks out of clarification and research.

- Assess fit before researching a single decisive technical question. Reuse relevant sources and cached answers, show the consulted documentation and preserve the initial verdict with an explicit retry if verification fails.

- Add optional background fit reviews for shortlisted results after a search or profile change. Cap new reviews per batch, reuse shared assessments and show live progress, questions and individual retries.

- Shortlist up to ten search results locally from the current CV profile. Show the related skills and profile sources in **Recomendadas para ti** and leave submitted applications out of the shortlist.

- Tailor each CV project to the vacancy's main responsibilities with up to three evidence-backed highlights. Keep projects together when checking claims.

- Share one fit assessment and clarification across the offer, assistant and CV draft. Show evidence, sector knowledge gaps, rating reasons, a drafting strategy and excluded CV claims. Add a healthcare analyst reference case.

- Add a Spanish assistant to reviewed postings and application details with four question shortcuts and persistent per-user conversations. Chat leaves fit verdicts and clarifications unchanged.

- Replace the retired OpenAI default with GPT-6.1 Terra and identify unavailable models in error messages across fit reviews, imports and CV drafting.

- Add Jobicy, Remotive and Tecnoempleo to search. Import postings from any portal with optional AI-assisted field suggestions and review fit directly from pending applications.

- Add an editable company board catalog, seven more employers, public Ashby listings and per-source coverage statistics for each saved search.

- Show the latest available fit verdict and any unanswered clarification per pending application, including grouped postings and saved assessments.

- Automatically shorten fit explanations over 45 words while keeping the assessed verdict and clarification question.

- Scope fit clarification questions to the evidence the vacancy requires and accept relevant personal project examples.
- Check the platform reference question for optional tools even when the predicted verdict matches.

- Add a live fit evaluation with four fixed synthetic vacancies, expected verdicts, explanation criteria and an offer-specific clarification.

- Allow an optional clarification on a search fit review and show the original verdict alongside the revised assessment and the candidate's answer.

- Ground search fit verdicts in the core duty, expected autonomy and demonstrated transferable work. Ask a focused question when a missing fact could change the verdict.

- Show a technical context warning alongside fit verdicts generated with rejected learning cards and preserve the warning with saved applications.

- Preserve verified learning cards from partially successful research and show individual rejection reasons in administration.

- Automatically research missing task knowledge during fit and CV generation using web sources, retain reusable cards, and expose research status in administration. Failed or incomplete research retries on a later analysis after one hour; successful research is reused for thirty days.

- Added editable task learning cards with baseline difficulty, prerequisites and transferable experience. Fit and CV assessments use relevant enabled cards to weigh candidate-specific gaps without double-counting related tools. Seeded three revisable cards for Agile delivery, Kubernetes application deployment and AWS production operations.

- Preserve the original saved fit assessment on repeated application saves and prioritize confirmed eligibility conflicts in fit guidance.

- Added on-demand fit reviews from search results. Reviews are reused while their inputs stay the same and saved with the application.

- Added sourced task notes for eleven infrastructure, networking, data and observability technologies.

- Added a staff technology dashboard with pending notifications, clipboard export, confirmed clearing and note publication.

- Require authentication by default across application views, including CV downloads and application updates.

- Added Spanish sign-in and sign-out flows and linked the staff administration site from search.

- Queue uncatalogued technologies mentioned in CV adaptation vacancies and let staff publish sourced task notes through Django admin.

- Added occupational context for 23 role titles and 38 technologies, selecting relevant notes for each vacancy.

- Lead CV fit reviews with actionable recommendations grounded in core duties and sourced backend task notes. Reserve hard exclusions for confirmed eligibility conflicts and collapse supporting evidence.

- Restyled newly generated CV PDFs with the compact single-column A4 layout, navy headings, aligned dates, and selectable text.

- Added a dark mode toggle across the local app that follows the system theme until the user saves a preference.

- Added a five-star fit rating alongside the short application recommendation, based on the assessed vacancy requirements and candidate evidence.

- Added evidence-based AI CV adaptation with vacancy requirement assessments, traceable draft claims, a separate fact-checking pass, and one optional offer-specific clarification.
- Preserved Lever list headings alongside their content in imported vacancy descriptions used for CV adaptation.

- Centralized the candidate background in a single editable Profile with free-text context and technical project details. Pending offer details now generate an editable AI CV with a preview and provide a PDF after saving.

- Defined the MVP scope for finding junior backend jobs in Spain, using Python, Django, HTML templates, and SQLite for the local app.
- Implemented stage one with editable, persistent search criteria, public Greenhouse boards for Typeform, Grafana Labs, and Elastic, per-company error messages, and links to the original postings. Remote listings with unclear geographic eligibility are marked as pending confirmation.
- Added this changelog and updated `AGENTS.md` to require a changelog entry for every project change.
- Started version control for the validated first stage and excluded virtual environments, installed dependencies, local databases, and credential files.
- Applied Tailwind to the search screen and added a reproducible CSS build. **View original posting** opens the listing in a new tab.
- Translated the README and changelog into English and documented the English-language convention for code and project documentation in `AGENTS.md`.
- Translated `AGENTS.md` into English and applied the existing English-language convention to that file.
- Added Prima and Lodgify through the public Lever API. Searches use shared criteria, combine results with the same posting URL, and show per-board failures alongside results from available boards.
- Added persistent first-seen dates and new and previous filters for the latest search. Refined technical and junior relevance and added labels for stated, missing, or unclear years of experience.
- Recognized plural graduate job titles as a junior ranking signal.
- Excluded postings with senior titles from search results.
- Grouped clear duplicate vacancies across posting URLs, retained their original source links, and shared first-seen dates with newly discovered links.
- Documented MVP completion, the roadmap for application tracking, CV generation, and hiring news, and the branch workflow for future changes.
- Added persistent application records, canonical posting links, and dated status history for the first stage of application tracking.
- Added an action to mark search results as applied and open their saved application details.
- Added a dedicated application list with status filters and links to saved application details.
- Added status updates and a dated status history to saved applications.
- Verified the full tracking workflow for grouped vacancies, including status filtering and access after a vacancy disappears from search.
- Added explicit application detail links and status controls to the application list.
- Documented the required branch, review, commit, push, and pull request sequence for each implementation stage.
- Added a local CV profile with editable contact details, skills, experience, projects, and education.
- Added a single-column CV template and a preview that uses the saved profile.
- Added editable CV drafts for search results, with profile-based suggestions and local approval.
- Added saved CV versions and downloadable PDFs that preserve the approved content.
- Added a sent CV version selector to application details, with links to the saved version and its PDF.
- Added a pending applications list, saved offer summaries, an inline CV editor with automatic version linking, and a submission action that records the exact CV sent.
- Expanded the CV profile with LinkedIn and GitHub links, languages and levels, and notes for future AI tailoring. Added on-demand experience, project, and education blocks with removable entries.
- Added OpenAI CV drafting in Spanish or English, with editable sections, preview, and PDF version linking from pending applications.
- Added local OpenAI configuration through an ignored `.env` file and a tracked example.
- Styled new CV PDFs from the reference layout with navy section rules, uppercase headings, clickable links, and indented bullets.
