# JobPilot

A local app for finding backend jobs on Greenhouse, Lever, Ashby, Jobicy, Remotive and Tecnoempleo. It saves search criteria in SQLite, flags new matches, and groups clear duplicates while keeping their source links. You can also add a posting from another site by pasting its URL and text.

## Roadmap

1. **CV tailoring and generation.** The base profile, template preview, offer-specific drafts, saved versions, PDF export, and sent CV links on applications are available.
2. **Hiring news.** Add a separate view for technology hiring announcements in Spain. Show the headline, date, source, short excerpt, and link to the original article. Mark new items and use a thumbnail when the source provides one for that use. Evaluate [Xataka's RSS](https://www.xataka.com/xataka/suscribete-a-xataka) and [RTVE's Economy RSS](https://www.rtve.es/rss/) first. [RTVE's employment portal](https://www.rtve.es/aqui-hay-trabajo/), [NoticiasTrabajo](https://www.noticiastrabajo.es/), and [Europa Press Economía](https://www.europapress.es/economia/) are candidates pending verification of a suitable feed or API. Link to the original company announcement when available.

Automated searches on [InfoJobs](https://developer.infojobs.net/) and [Adzuna](https://developer.adzuna.com/overview) are pending developer credentials and a coverage trial. Both sites can be used through manual import. Automated application submission remains outside the current roadmap.

## Run locally

Use Python 3.10 or later. Run these commands from the project root. In the shared workspace, use WSL.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python manage.py migrate
.venv/bin/python manage.py runserver
```

Open [JobPilot](http://127.0.0.1:8000/). **Save criteria** (`Guardar criterios`) saves the form without querying the sources. **Search jobs** (`Buscar ofertas`) saves the criteria and queries the configured boards. **View original posting** (`Ver anuncio original`) opens the listing in a new tab.

## Search criteria and coverage

- The default search covers Spain and all work arrangements, using the terms backend, junior, Python, API, and integrations. You can change the location, work arrangement, and comma-separated search terms.
- One whole-term match in the title or description is enough to pass the text filter. Postings with senior titles are excluded from every search. Results prioritize confirmed locations, relevant technical and title matches, junior titles, and clearly stated experience around two or three years. The result explains the matching terms and any ranking signals used.
- For Spain, the app recognizes the country and a set of common cities and regions. Remote listings with broad locations such as “Remote” or “EMEA” are marked as pending confirmation. Selecting a specific work arrangement includes only postings where the app recognizes that arrangement. The app uses structured source data when available and falls back to free text, so coverage depends on the information each posting provides.
- Open **Administración → Gestionar bolsas de empleo** with staff permissions to add or edit a company, source and public board identifier, or toggle active boards. Changes apply on the next search. Migration 0019 imports the original Greenhouse and Lever settings once and adds seven boards. The standard catalog starts with twelve companies.
- [Greenhouse](https://developers.greenhouse.io/job-board.html) uses the board token. [Lever](https://github.com/lever/postings-api) uses the site identifier and the European server for `jobs.eu.lever.co`, global otherwise. [Ashby](https://developers.ashbyhq.com/docs/public-job-posting-api) uses the board name from `jobs.ashbyhq.com/{name}`. Only listed Ashby postings are shown.
- Migration 0020 adds three enabled public feeds to the same catalog. Each portal has a single board with token `public` and a coverage label. The employer comes from each posting. No API credentials are required.
- [Jobicy](https://jobicy.com/jobs-rss-feed) supplies its Spain remote feed, with up to ten pages of 100 postings per search. [Remotive](https://remotive.com/remote-jobs/api) provides a public remote feed delayed by 24 hours. [Tecnoempleo](https://www.tecnoempleo.com/ofertas-empleo-rss.php) provides the latest postings via its [general RSS feed](https://www.tecnoempleo.com/alertas-empleo-rss.php). Feed coverage is limited to the listings the source returns. The location filter is applied locally and cannot expand a feed's coverage.
- Successful feeds are cached before filtering for 15 minutes for Jobicy and Tecnoempleo and six hours for Remotive. The local process keeps this cache in memory. Restarting it clears the cache.
- **Cobertura de la última búsqueda** shows successful boards, postings received and matching groups per source. A shared vacancy counts once per contributing source and once in the combined results.
- All sources use the same search criteria. Results sharing a canonical posting URL or a company and vacancy reference are grouped. Without a shared reference, postings from different sources must match on company, title, location, and known work arrangement and have closely matching descriptions (at least 30 words each and 97% word-sequence similarity). Conflicting references keep distinct URLs separate. Each group retains the original links and their sources.
- Company board requests use a five-second timeout and public feeds use ten seconds per request. If a board fails, the app identifies the source and shows matches from successful boards.

## Import a posting

Select **Añadir oferta** from search or pending applications. Paste the original HTTP(S) URL and full posting text. JobPilot stores the link without fetching it. Fill in the job title and employer, plus the location and work arrangement when available. **Completar datos con IA** optionally sends only the pasted text to OpenAI to suggest missing fields for review. Manual entry works without an API key.

**Guardar en pendientes** saves the posting regardless of current search filters. An existing canonical URL links back to the saved application and preserves its status and content. Importing leaves search history and the current results intact. Use **Ver encaje** in pending applications to assess the saved text and answer questions after subsequent searches. The application detail also supports CV tailoring.

## New and previous results

Each canonical posting URL is recorded the first time it matches a search. A group uses the earliest first-seen date among its links, and newly discovered links in that group inherit that date. The first search marks all its matches as new. A posting remains new within the saved results of the search that first found it. On later searches it appears as previous when it matches again, even if a board was temporarily unavailable or the criteria changed.

Use **All** (`Todas`), **New** (`Nuevas`), or **Previous** (`Anteriores`) to filter the latest results. Reloading or changing this filter does not query the sources again. A failed board's matches may be absent from the latest results, while previously recorded first-seen dates are preserved.

Experience labels distinguish explicit years and ranges, missing years, and ambiguous statements. A posting with conflicting or unclear numbers is flagged for confirmation. The labels reflect the wording recognized in the posting.

## Profile recommendations

Open **Recomendadas para ti** to see up to ten matches from the latest search. The shortlist is recalculated locally when you load the results, so profile edits take effect without another search. It uses no OpenAI calls and leaves search history, applications and fit reviews unchanged. Manual imports outside the search results stay in pending applications.

JobPilot matches whole terms and related English and Spanish expressions against the CV headline, project contributions and technologies, work history, skills, summary and education. It shows up to three related areas or tools and their profile sources on each selected result. A project can demonstrate related work in another sector. A match does not establish proficiency, years of experience or eligibility.

The shortlist favors junior titles, work mentioned in the candidate's headline and the vacancy title, multiple related skills, early-career experience ranges and confirmed locations. General tools alone do not qualify. Specialist roles, explicit senior requests and clear minimums of four years or more lose priority. Ties follow the original search ranking. Submitted applications are excluded, including matches through secondary source links. Only the highest ranked result for a company and normalized title appears in the shortlist. **Todas** keeps the full results and their original order.

## Automatic fit reviews

Set **Máximo de valoraciones automáticas con IA** in the search form. Zero (the default) keeps assessments manual. With a limit from 1 to 10, each search or change to professional profile data can start up to that many new reviews of the current shortlist. Saving search criteria, reloading the results, editing only contact fields and sending a chat message do not start a batch. Changes to the search terms, location or modality require a new search.

Automatic reviews send the professional profile and posting to OpenAI. The limit counts offers. Each review starts with one assessment. Research, reassessment and shortening a long explanation may each use an additional request. **Recomendadas para ti** shows current progress, verdicts, questions and any failures. Use **Ver encaje** for the full assessment or **Reintentar análisis** for an individual failure.

Run `.venv/bin/python manage.py migrate` before using this version. The local Django process runs one background worker with a separate database connection. It assesses each posting independently. SQLite tracks progress while the queue runs in memory. Keep the server running to finish the batch. After an interruption, running stages expire after five minutes and waiting stages after 45 minutes. A subsequent search can then pick them up. Disabling automatic reviews prevents new batches and lets outstanding work finish.

## On-demand technical research

The first assessment uses the posting and candidate evidence, including any previous clarification. JobPilot requests research only when a specific technical fact could change the verdict for a required core duty. The decision must identify a quoted requirement and a named technology. Optional tools, candidate history and unstated employer expectations are outside the research scope.

Migration 0023 stores web answers by normalized question for reuse across postings for 30 days. On a cache miss the research request contains the technical question and up to six matching local references. The resolver can use an enabled local reference with a supporting excerpt or consult primary documentation through OpenAI web search. For web answers JobPilot checks that the HTTPS URL occurs in the provider's sources, completed page opens or citations. This checks provenance, not the accuracy of the interpretation.

Only the selected answer goes into one final assessment. **Comprobación técnica** shows the answer and source. If verification or reassessment fails, the initial verdict and question remain available. **Reintentar comprobación técnica** retries the unresolved step. Reloads do not trigger research. Existing assessments are snapshots. Editing unrelated cards does not invalidate them. Historical reviews remain saved, and the new prompt uses a separate cache key.

## Shared assessment

**Ver encaje**, automatic reviews and **Adaptar CV a la oferta** use one assessment for the current posting, professional profile and model configuration. Starting with the CV creates the assessment if needed. The assistant reads the verdict and the same supporting evidence. Answering the assessment question from either form updates the verdict and keeps the answer scoped to that posting, including when a later drafting step fails.

Open **Ver motivos** to compare up to ten requirements with excerpts from the posting and candidate evidence. JobPilot distinguishes prior sector knowledge from preferred work experience, and missing evidence from confirmed gaps. An explicitly missing core sector prerequisite can make a role low priority even when transferable skills exist. An unconfirmed prerequisite calls for clarification. Preferred extras do not reduce the rating.

Stars express fit. One star indicates a confirmed conflict with a non-negotiable condition. Two indicate a substantial mismatch or multiple confirmed gaps in core work. Three indicate unresolved fit. Four indicate a recommendation with secondary or manageable gaps. Five indicate evidence for all assessed requirements. Each rating includes a short explanation.

A central responsibility may be learned after joining. JobPilot separates mentored or team-dependent tasks from the skills needed on entry. Demonstrated entry work can warrant four stars while future tasks remain to be learned. Optional experience never costs stars. A large gap between documented adjacent experience and a required core technical task warrants two stars. Missing profile evidence alone leaves that requirement unconfirmed.

When the candidate already demonstrates a core duty, another large partial gap needs an entry requirement quoted from the posting to lower the rating to two stars. Otherwise JobPilot keeps three stars and flags the uncertainty. **Ver motivos** includes the supporting quote when it differs from the task.

**Cómo enfocar tu candidatura** shows the strategy and the examples selected before drafting. CV lines must reference candidate evidence. The independent verification step separates unsupported lines and their citations from the draft. Only the generated text is checked. Manual edits remain the candidate's responsibility.

The AI draft selects up to three contributions per relevant project. It ranks central work ahead of supporting tasks and preferences, keeping the strongest projects first. For example, a billing application can demonstrate payment rules for a functional analyst vacancy or API behavior for a backend vacancy. If the assessment lists only prerequisites, the draft uses the role and posting text to identify transferable work. Project headings and contributions must survive verification together for an entry to appear.

Existing saved assessments remain readable. The next explicit assessment or AI draft uses the updated criteria and carries forward the previous clarification. JobPilot does not rewrite saved CVs or the original assessment snapshot.

## Review a posting and ask questions

Opening a posting shows three steps. **Resumen** highlights the main terms and provides the full description on demand. **Mi encaje** lets you request a review or clarify a gap. **Preparar CV** opens the editor for a saved posting. For submitted applications, the last step shows **CV enviado**. Existing CVs remain directly accessible.

Open **Asistente** from any step to type a question of up to 2,000 characters or choose a suggested question. The greeting is local. Opening the chat makes no AI request. Each question sends the posting, relevant local technical notes and up to eight recent exchanges to OpenAI. After a fit review, questions can also use professional profile evidence, the assessment and any clarification. Structured contact fields are excluded. The assistant does not search the web, change the verdict, record clarifications, edit the CV or submit an application.

Migration 0021 stores successful question and answer pairs in SQLite per signed-in user and canonical posting. Links grouped into one saved application share history.

## Record an application

Select **I'm interested** (`Me interesa`) on a search result to save it under **Pending applications** (`Pendientes de aplicar`). Open the offer there to see its saved summary, original links, and CV editor. Future results with a known posting link open the same record.

After applying on the original site, choose **Mark as applied** (`Marcar como aplicada`) in the application detail. JobPilot records the application date, assigns **Applied · Awaiting response** (`Aplicada · Pendiente de respuesta`), and moves it to **My applications** (`Mis candidaturas`).

Open **My applications** (`Mis candidaturas`) from the search page or an application detail page. The list shows the newest applications first, with their company, location, application date, and current status. Filter by status, update the status from a card, or select **View application** (`Ver candidatura`) to open its details and original links. The list keeps its current filter after a status update.

To update an application, select any status on its detail page and choose **Save status** (`Guardar estado`). The page shows a chronological status history with the date and time of each change. Saving the current status again leaves its history intact.

## Practice an interview

Run `.venv/bin/python manage.py migrate` to install migration 0031. Open **Practicar entrevista** on a submitted application, on the interview board cards or next to a prepared CV. Each user has independent general and technical practices per application. The technical track opens by default for technical interviews and assessments.

JobPilot uses local templates to prepare five questions from the posting, the most recent fit requirements and visible projects or experience in the linked CV. A technical case uses a matching topic from the posting when available. The first save freezes the prompts and excerpts. Use **Gestionar práctica** to clear that mode and start again with updated material.

Use the timer, mark questions for another attempt and open **Ver repaso** to print your notes. Saving answers never changes the application, fit, profile or CV. **Revisar con IA** is optional and sends only the question, displayed excerpt and current answer to OpenAI. The answer is saved before the request. Editing the answer invalidates the previous feedback.

## CV profile

Run `.venv/bin/python manage.py migrate` to add private profile drafts. Open **Perfil** from the search page. Expand any of the eight sections to edit it. The summary shows confirmed information. The **Borrador** label identifies changes you can resume. Each signed-in editor has a separate draft in SQLite. The local app still shares one confirmed candidate profile.

Edits are saved automatically after a short pause. Wait for **Borrador guardado** before leaving. **Guardar borrador** also works without JavaScript. **Guardar solo esta sección** confirms one section while preserving unfinished edits in the others. **Guardar perfil** confirms all pending sections together. You can discard a single section or the entire draft. Drafts never trigger AI calls or change recommendations. Confirming professional changes can trigger a batch when automatic reviews are enabled.

See the [profile data model](PROFILE_DATA_MODEL.md) for the current storage contract and confirmation rules.

### Review a public GitHub project

Run `.venv/bin/python manage.py migrate` to install migration 0030. Open **Mi perfil → Proyectos de GitHub → Analizar repositorio**. Enter the public repository URL or select one from your saved projects. Optionally enter a relative folder such as `backend/api`. A blank folder includes the whole repository. Explicitly authorize the read for each analysis.

JobPilot reads the latest commit on the default branch and the list of paths through the public GitHub REST API. It reads only eligible blobs in the selected folder, using the pinned tree and blob identifiers. It uses no GitHub credentials. A rate limit or unavailable project leaves existing reviews intact. The implementation uses the [commits](https://docs.github.com/en/rest/commits/commits), [trees](https://docs.github.com/en/rest/git/trees) and [blobs](https://docs.github.com/en/rest/git/blobs) endpoints.

Local rules inspect up to 15 UTF-8 files of at most 96 KiB each, in path order, across Python, JavaScript, TypeScript, Java and SQL. Hidden paths, common secret and data files, vendored code, symlinks, submodules and recognizable generated files are skipped. These are conservative patterns and may miss implementations or misread code. A partial review can be narrowed to a smaller folder. A repeated URL, folder and commit reopens the existing private review.

Follow the pinned file links to check a suggestion. Use **Describir mi aportación** to describe your own task, choose your level of autonomy and confirm your contribution. The default visibility is assessment only. CV drafting requires explicit permission. Private references and source code stay out of AI requests. Only confirmed examples use the existing shared profile and automatic assessment settings. Deleting the analysis preserves confirmed examples. Edit, pause or delete those independently under **Competencias y ejemplos**.

### Job preferences and personal fit

Run `.venv/bin/python manage.py migrate` to install migration 0029. After saving a profile, open **Mi perfil → Preferencias laborales**. Choose roles, sectors, locations, work arrangements, travel, relocation, start conditions, learning interests or pay. Save each preference explicitly. Multiple values are alternatives. A location can apply only to hybrid and onsite jobs so that it does not restrict remote work. Preferences are shared with other editors of the same local profile. Only the creator can change or remove them.

Expand **Encaje personal** on a result, pending application, saved posting or fit page to see how each condition was assessed. **Indispensable** requires a match. **Excluyente** marks an unwanted condition. A clear conflict removes a job from **Recomendadas para ti** while keeping it in **Todas**. Matching **Preferible** conditions improve the order of professionally relevant results. Unknown terms remain pending and do not disqualify an offer.

The comparison uses local Spanish and English patterns and can miss unusual wording. Explicit travel frequencies of one to four trips per year count as occasional. A duration in weeks alone leaves frequency open. Salary comparisons require an explicit currency (EUR, USD, GBP or CHF), gross or net basis and yearly, monthly or hourly period. Partial overlaps and incomparable units need confirmation. JobPilot performs no currency or payroll conversions. Preferences are kept out of CVs, chat and professional fit requests. Editing them updates the next local comparison without starting a new AI batch.

### Reuse an offer clarification

Run `.venv/bin/python manage.py migrate` to install migration 0028. Open **Mi perfil → Aclaraciones de ofertas** or **Revisar para mi perfil** next to an answered fit question. The original answer stays with the offer. Edit the topic and statement to keep only the relevant detail. **Guardar propuesta privada** saves work for the current editor. Uncertain answers can stay here without affecting assessments.

**Confirmar en mi perfil** makes the statement available to future fit reviews and the offer assistant, including OpenAI requests. Positive experience can inform local recommendations. Select the CV option explicitly to allow it in AI drafts. Explicit absences are for assessment only. The editor who confirmed a statement can update it or use **Retirar del perfil** to stop reuse. Prior assessments, conversations and CV versions retain their history.

### Guided interview and profile diagnosis

Run `.venv/bin/python manage.py migrate` to install migration 0027. Open **Mi perfil → Revisar mi perfil**. This saves unfinished section edits as a private draft. The interview compares confirmed fields and examples with saved assessments of pending applications and the latest search. It runs locally, without requesting additional assessments or sending answers to OpenAI.

Each question explains why it appears. Expand related postings to inspect the original requirements. The local rules recognize selected English and Spanish tasks and technology aliases. Unrecognized or ambiguous requirements may not generate a question. The sidebar lists the status of each section, active examples, drafts and pending questions.

**Guardar y continuar** saves a private answer and advances to the next question. **Respuestas** allows corrections. **Posponer 7 días** and **Omitir pregunta** leave the profile unchanged. Resume either from **Pospuestas y omitidas**. Unsubmitted text is discarded on navigation.

Choose **Añadir al borrador** to stage a missing field, then confirm it in **Mi perfil**. For a task you performed, **Revisar como ejemplo** opens the competency editor with the answer filled in. Check the source, autonomy and CV permission before confirming. A correction to the private answer leaves any previously staged or confirmed copy unchanged. Edit that copy in its corresponding profile section or example. Confirming professional changes follows the existing automatic assessment settings.

### Competencies and examples

Run `.venv/bin/python manage.py migrate` to install migration 0026. Open **Mi perfil → Competencias y ejemplos** or **Añadir ejemplo de competencia** on a saved job, project or course. Describe an action once, link one or more skills and choose how independently you used each one. The context, outcome, dates, skill-specific task, limits, last use and confidence details are optional. Known technology aliases such as DRF and Django REST Framework share an entry. Each example has its own confirmation button. Opening the example editor saves pending changes to the profile sections in your private draft. The example form itself saves only on confirmation.

The default **Solo para valorar el encaje** allows recommendations, fit assessments and job assistant conversations. Confirmed examples belong to the shared candidate and can be sent to OpenAI. Choose **También para adaptar el CV** to allow an example to support AI-generated CV claims. This permission covers the example only. Existing information in other sections remains independently available. Manual previews and saved versions do not change automatically.

Edit, pause or delete an example from its detail page. If a linked row changes or disappears, the example drops out of use and the profile flags it for review. Only confirmed, current examples affect new assessments. Historical reviews, conversations and CV snapshots remain available.

### Import a CV

Install the requirements and run `.venv/bin/python manage.py migrate` before using **Mi perfil → Importar CV**. Opening the importer saves current edits to your private draft. Paste text or choose a text-based PDF (up to 12 pages), DOCX or UTF-8 TXT. Files are limited to 4 MB and extracted text to 32,000 characters. Scanned pages require separate text recognition.

Local extraction works best with a name and headline at the top, Spanish or English section headings and one entry per line. Use `Role | Company | 2021 - 2023` or `Qualification | Institution | 2020`, then list the details below. Check dates, names and line breaks, especially with multi-column documents. For unusual layouts you can explicitly enable OpenAI. JobPilot sends filtered professional text using the configured CV model. Personal details may remain in free text. The original file stays local.

Compare each suggestion with the current values and its supporting excerpt. **Añadir al borrador** stages the selected changes. **Descartar selección** rejects selected suggestions. Leave others unchecked to resume later. Check imported fields and complete any missing required values before confirming. Reimporting identical text opens the existing review. **Eliminar importación** deletes the private review and allows a fresh import, including a retry with a different extraction method. It leaves drafts and confirmed content intact.

### Edit profile entries

Experience, projects, and education start with one block each. Use **Add experience** (`Añadir experiencia`), **Add project** (`Añadir proyecto`), or **Add education** (`Añadir formación`) to insert another block. Use **Remove block** (`Eliminar bloque`) to mark it for deletion or **Undo removal** (`Deshacer eliminación`) to restore it before saving. The profile is stored in the local SQLite database.

After saving, select **Preview CV** (`Ver vista previa del CV`) to see a single-column CV with the latest saved information. Empty fields and sections are omitted.

Use **Tailor CV** (`Adaptar CV`) in a pending application. Review the suggested entries, edit the summary, and use **Update preview** (`Actualizar vista previa`) to review the result. **Save CV** (`Guardar CV`) stores the content and PDF and links the prepared version to the application automatically.

To enable AI features, copy `.env.example` to `.env` in the project root, or open the existing `.env` file. Fill in `OPENAI_API_KEY=` with your key and restart Django. Git ignores `.env`. Values already set in the server environment take precedence over the file. Fit reviews, technical research, imports and CV drafting default to `gpt-6.1-terra` with low reasoning effort. To override it, set `JOBPILOT_OPENAI_MODEL` to an available Responses API model with Structured Outputs and web search support. If an old model is unavailable, remove the override or update it and restart Django.

In a pending application, choose Spanish or English and select **Generate AI draft** (`Generar borrador con IA`). JobPilot sends professional profile text, additional notes, and the saved offer description to OpenAI. The structured contact and profile-link fields are added locally when building the preview and PDF.

Edit any section and select **Update preview** (`Actualizar vista previa`) or **Save CV** (`Guardar CV`). Generation and preview leave the current saved version intact until you save the edited text. Use **Tailor CV manually** (`Adaptar CV manualmente`) for the profile-selection workflow.

Marking the application as applied records the prepared version as the sent CV. Open it or download its PDF from the same detail page. If you used a different version, the application lets you correct the link using saved versions from its original postings. All saved versions are also available under **Saved versions** (`Versiones guardadas`) in the CV profile.

## Build the styles

The compiled CSS is included. To rebuild it after editing the templates or `assets/jobpilot.css`, use Node.js 24 and npm from the project root.

```sh
npm ci
npm run build:css
```

## Tests

Run `.venv/bin/python manage.py evaluate_fit` to compare live fit responses with five
fixed synthetic vacancies and synthetic profiles. It uses the configured OpenAI
API key for up to seven initial assessments, including two clarifications. The same
on-demand research rules apply. Each explanation over 45 words triggers one additional shortening request.
It does not read candidate records or save reviews. The command exits with
an error on verdict mismatches, invalid responses or a broken clarification flow.
Compare each rationale with the printed criterion even when the verdict matches.
Live results can vary between runs.

```sh
.venv/bin/python manage.py test
.venv/bin/python manage.py check
```

The test suite uses fixture responses in place of network requests. To verify the live integration, select **Search jobs** with access to Greenhouse and Lever and then select **View original posting** on a result from each source.

The application tracking tests cover the full workflow from finding a vacancy to recording it, updating its status, and reopening it from the filtered application list. They also verify that a grouped vacancy with several original links creates one application and that its links and status history remain available after the vacancy disappears from search results.
