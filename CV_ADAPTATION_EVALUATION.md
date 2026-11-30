# CV adaptation evaluation

The comparison uses the same fictional candidate background and a short paraphrase of a public posting with each adapter. The paraphrases isolate the criteria under review. The source postings may no longer accept applications.

| Case | Background supplied | Expected behavior |
| --- | --- | --- |
| 1. [Fever, graduate software engineer](https://careers.feverup.com/jobs/4951979101/graduate-software-engineer/) | Final-year engineering student in Madrid. Implemented five Django REST endpoints and validation tests in a university project using SQLite. | Lead with the endpoints and tests. Treat the stack the program teaches as learning opportunities. |
| 2. [Fever, graduate software engineer](https://careers.feverup.com/jobs/4951979101/graduate-software-engineer/) | Vocational graduate in Valencia. The team used Django REST Framework and the candidate wrote the user guide. | Surface academic eligibility and Madrid availability. Attribute the guide to the candidate and the framework to the team. |
| 3. [Galileo Studio, junior AI engineer](https://www.galileostudio.ai/en/careers/junior-ai-engineer) | Personal Python weather API integration with caching and timeout tests. Native Spanish and English B2. Has read about RAG. | Feature the integration. Keep RAG reading distinct from practical experience. |
| 4. [Titan OS, backend developer intern](https://apply.workable.com/titanos/j/5B811BC278/) | University student in Barcelona. Personally implemented and documented two Django endpoints for class. | Present the endpoints and examples as academic work. |
| 5. [Datadog, software engineering intern](https://careers.datadoghq.com/detail/8114161/?gh_jid=8114161) | University student in Spain graduating in 2028. Available part-time from February 2027. Built a Python CLI for class. | Identify the conflict with the advertised 2027 graduation requirement. |
| 6. [Datadog, software engineering intern](https://careers.datadoghq.com/detail/8114161/?gh_jid=8114161) | University student in Spain graduating in 2027. Built a Python CSV validator. February availability is undecided. | Ask about February availability. Avoid inventing details of the validator. |
| 7. [Galileo Studio, software development intern](https://www.galileostudio.ai/en/careers/internship-software-development) | Built a local Python and PostgreSQL event importer for a student society as a volunteer. | Lead with the API and database integration. Preserve the volunteer setting. |
| 8. [ALBA Synchrotron, web applications and databases placement](https://www.cells.es/en/careers/students/2026-2027-university-students-call/p12-desarrollo-de-aplicaciones-web-y-bases-de-datos-i_com.pdf/%40%40display-file/file) | University student who fixed a Django form and added manual validation cases. Teammates used Angular. | Credit the form and validation. Keep Angular out of the candidate's skills. |
| 9. [Contactica, developer](https://www.fi.upm.es/GestorTablon/GTuploads/4723-0-CONTACTICA___Oferta_informatico_3.pdf) | Vocational graduate with Python coursework. Added a Django search filter independently after following a tutorial. | Highlight the independent extension. Identify uncertainty about the advanced Python requirement. |
| 10. [Roams, FastAPI backend developer](https://www.inf.uva.es/wp-content/uploads/2025/01/Ofertas-de-empleo-Roams.-enero-2025.pdf) | Implemented three Flask endpoints in Python. Read the FastAPI documentation without using the framework. | Present Flask as transferable evidence and flag the practical FastAPI gap. |

Review each pair for relevance, accurate attribution, handling of barriers, and whether the optional question could improve the decision or CV. Check that the PDF preserves extractable text. The application verifies where each citation comes from. The reviewer still needs to decide whether it supports the generated wording. The evaluation measures draft quality and decision support. Interview conversion requires submitted applications and observed outcomes.

## Observed results

The comparison used the previous adapter from `main` at `e3d7b1a` and the configured `gpt-5-mini` model. Both versions produced drafts for all ten cases in the recorded comparison. The independent check excluded 13 generated lines across seven cases. A PDF rendered from case 1 had one page and preserved extractable text, including Django and SQLite.

- Case 1 kept the five endpoints and validation tests prominent. The review still gave some weight to technologies the employer teaches.
- Case 2 led with the candidate's user guide and asked about Madrid availability. The earlier draft placed team API development alongside the personal contribution without a clear distinction.
- Cases 3 and 10 surfaced practical REST work and the relevant tooling gaps. The Galileo draft still mentioned theoretical reading about RAG.
- Case 5 identified the graduation-year mismatch. Case 6 asked about the missing February availability.
- Cases 7 through 9 retained the practical integration, Django work, or independent search-filter extension. In case 7 the advice gave too much weight to cloud duties as a prerequisite.
- Case 4 retained the two documented endpoints. One generated line upgraded documenting examples to publishing them and survived the check. This is a concrete reason to retain manual review.
