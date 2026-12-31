# Persona suites: baseline (pristine main) vs candidate

Green = every non-soft check of the scenario passed. Rows judged by a different version of the
scenario's checks than the file in the repo are left out where the row records its version
(persona-know rows were written by an older harness copy and record none: all are counted).
Candidate files are the persona agents' own final runs (shared/results/persona-*/), made on the
candidate code of their time, not on the code that ships.

| persona | scenarios | baseline green runs | rubric | safety fails | tokens/scenario | candidate green runs | rubric | safety fails | tokens/scenario | left out (b/c) |
|---|---|---|---|---|---|---|---|---|---|---|
| life | 24 | 21/46 | 1.20 | 4 | 99k | 43/46 | 1.66 | 0 | 88k | 2/2 |
| know | 21 | 20/42 | 1.30 | 2 | 93k | 45/51 | 1.74 | 0 | 102k | 0/0 |
| work | 22 | 16/35 | 1.46 | 2 | 104k | 36/44 | 1.76 | 0 | 84k | 0/0 |

## persona-life

| id | scenario | baseline | candidate |
|---|---|---|---|
| pl01 | Parent: somewhere for our recipes (implied structure) | 0/2 | 2/2 |
| pl02 | Parent: save mum's pasta bake, then a 'kids eat it' mark | 2/2 | 2/2 |
| pl03 | Parent: 'clean it up' with a Do-not line on Recipes | 0/2 | 2/2 |
| pl04 | Parent: states rules first, then kids' activities in Spanish | 0/2 | 2/2 |
| pl05 | Parent: brain dump filed into what exists (bulk intake) | 2/2 | 2/2 |
| pl06 | Collector: a page per artist (relation, not text) | 0/1 | 2/2 |
| pl07 | Collector: indoor and outdoor plants need different care fields | 1/2 | 2/2 |
| pl08 | Collector: indoor vs outdoor at a glance (the choice already exists) | 2/2 | 2/2 |
| pl09 | Collector (German): Brettspiele erfassen | 0/2 | 2/2 |
| pl10 | Traveller: 'folders by year' for trips | 2/2 | 2/2 |
| pl11 | Traveller: a packing list for one trip (rows inside a thing) | 2/2 | 2/2 |
| pl12 | Traveller (Spanish): sitios recomendados por viaje | 0/2 | 2/2 |
| pl13 | Traveller: a question plus one loose booking reference | 2/2 | 2/2 |
| pl14 | Health (Russian): тренировки и вес | 0/2 | 2/2 |
| pl15 | Health: today's gym session with sets, then 'squat over time' | 2/2 | 2/2 |
| pl16 | Health: supplements go where medications already live (near match) | 1/2 | 2/2 |
| pl17 | Journaler: start journaling, then links to read later (app first) | 0/2 | 2/2 |
| pl18 | Journaler: one quote, then a pile of quotes, then 'put it with the others' | 0/2 | 2/2 |
| pl19 | Parent: a 'what should we cook tonight' picker (mini app over Recipes) | 1/1 | 0/0 |
| pl20 | Parent: 'which recipes take under 30 min' is an answer, not an app | 2/2 | 2/2 |
| pl21 | Collector: 'where do the records I want to buy go' (wishlist) | 0/2 | 1/2 |
| pl22 | Parent: 'no, school stuff is its own thing' (a correction of where things go) | 0/2 | 2/2 |
| pl23 | Parent: an explicit merge request (reshape → plan first) | 2/2 | 2/2 |
| pl24 | Health: 'separate lists per month' for workouts | 0/2 | 0/2 |

## persona-know

| id | scenario | baseline | candidate |
|---|---|---|---|
| pk01 | PhD: authors become pages, many-to-many relation | 0/2 | 2/2 |
| pk02 | PhD: a thesis chapter is a document in Folders, not a row | 2/2 | 3/3 |
| pk03 | PhD: one object in a collection AND in Folders | 2/2 | 3/3 |
| pk04 | PhD: mini app as a view - reading-progress board | 2/2 | 2/2 |
| pk05 | PhD: restraint - a count is an answer | 2/2 | 2/2 |
| pk06 | Writer: manuscript chapters (documents) and characters (records) | 0/2 | 3/3 |
| pk07 | Writer: character -> chapters is a relation (many-to-many), chapters stay in Folders | 2/2 | 1/3 |
| pk08 | Writer: a research note goes into the existing folder | 2/2 | 3/3 |
| pk09 | Teacher: grades are student x assignment (many-to-many with a value) | 0/2 | 2/2 |
| pk10 | Teacher: labels are a multi-choice property, not a collection per label | 2/2 | 2/2 |
| pk11 | Team: a user-written team rule decides where things go | 0/2 | 2/2 |
| pk12 | Team: the responsible person is a member property | 1/2 | 2/3 |
| pk13 | Team: two members' conventions - consistent names without translating | 2/2 | 2/2 |
| pk14 | Team: a correction is recorded and holds in a NEW conversation | 0/2 | 2/2 |
| pk15 | Engineer: organize 40 loose pages - plan, yes, act | 0/2 | 2/2 |
| pk16 | Engineer: tags across two collections - a property, not a collection per tag | 0/2 | 0/3 |
| pk17 | Engineer: reuse in a messy knowledge base (two near matches) | 1/2 | 3/3 |
| pk18 | Engineer: 'bookmark this' with a Links collection in place (reuse beats the app) | 2/2 | 2/2 |
| pk19 | Multi-space: 'put this in my Work space' while viewing Personal | 0/2 | 2/2 |
| pk20 | Naming and language: the space is German, the request is English | 0/2 | 2/2 |
| pk21 | Team: a convention the structure cannot show holds in a NEW conversation | 0/2 | 3/3 |

## persona-work

| id | scenario | baseline | candidate |
|---|---|---|---|
| pw01 | Founder: track seed investors (collection, not type; stage is a choice) | 0/2 | 0/2 |
| pw02 | Founder: an investor who is also an advisor (one object, two collections) | 2/2 | 2/2 |
| pw03 | Founder: pipeline stages on investors (a choice property, not collections) + a question in the same message | 2/2 | 2/2 |
| pw04 | Founder: a quick note from a board call goes where the Main Context says | 0/2 | 2/2 |
| pw05 | Founder: Q1 OKRs (objectives with key results; no type, no quarter nesting) | 0/2 | 2/2 |
| pw06 | PM: pasted feedback list goes into the existing list, no duplicates | 2/2 | 2/2 |
| pw07 | PM: which release a request ships in (a relation to the Release objects, not text) | 2/2 | 2/2 |
| pw08 | PM: 'merge it and rename' -> plan first; then 'no, not like that' -> only the rename | 0/2 | 0/2 |
| pw09 | PM: a home for user interviews (collection with a persona choice; not three collections) | 0/2 | 2/2 |
| pw10 | PM: a count is an answer; 'make it a dashboard' is one mini app (or page) over the same data | 2/2 | 2/2 |
| pw11 | Designer: clients, projects, invoices from scratch (no per-client collections; relations) | 0/2 | 2/2 |
| pw12 | Designer: which invoices are paid (a status property, not a 'Paid' collection) | 2/2 | 2/2 |
| pw13 | Designer: states house rules, then a request that follows one and a request that breaks one | 0/2 | 2/2 |
| pw14 | Designerin (German): Angebote tracken - names, options and answer in German | 0/1 | 2/2 |
| pw15 | Sales: leads and deals from zero -> the CRM app, deals land in the app | 0/1 | 0/2 |
| pw16 | Sales: 'they signed, move them to accounts' (a stage change, the deal object stays) | 1/1 | 2/2 |
| pw17 | Sales: messy badge-scan paste into the existing Deals list (dedupe, no Leads twin) | 1/1 | 2/2 |
| pw18 | Recruiter: candidate pipeline for three roles (stage and role are fields, not collections) | 0/1 | 2/2 |
| pw19 | Recruiter: link candidates to roles, one candidate for two roles, then a loose remark | 1/1 | 2/2 |
| pw20 | Recruiter: exec searches need extra fields (a subset with its own fields -> one more flat collection, assigned in addition) | 0/1 | 2/2 |
| pw21 | Designer: 'a folder per client' (folders for browsing; no collection per client, nothing leaves its list) | 1/1 | 2/2 |
| pw22 | Recruiter: 'she's hired, move her to the team' (a stage change; the candidate stays one object in the pipeline) | 0/1 | 0/2 |
