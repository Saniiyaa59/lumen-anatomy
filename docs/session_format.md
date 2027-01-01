# Session format

**Status: proposal (2026-11-14), version `lumen.session/0.1`. Not yet agreed by both of us.** It is shared between the browser and the backend, so neither side should change it alone.

A study session is a back-and-forth. The browser sends the student's request and, later, their clicks. The backend sends a plan, then one part at a time, then a summary. This page describes that data. It does not describe how the backend stores a session or what it gives the agent.

- Types and the check on the frontend: `frontend/src/session/format.ts`
- Models on the backend: `backend/app/session_schemas.py`
- A complete example: `assets/fixtures/sessions/coronary_arteries.json`

## Rules that apply everywhere

- **JSON, with snake_case field names**, as in `/api/command`.
- **Ids come from the atlas export.** Structure ids are those in `assets/regions/heart/structures.json`. Piece ids are those in `centerlines.json`, such as `anterior_interventricular_artery.0`.
- **Distances are in metres along one centre-line piece**, measured from the start of that piece.
- **Every piece of text the student reads carries a source**, except a case's patient story, which is invented.
- **The browser grades clicks.** It already holds the centre lines, so feedback is immediate. The backend is told the result.

## Building blocks

| Name | Fields | Meaning |
| --- | --- | --- |
| Statement | `text`, `source` | One or two sentences and where they came from |
| Place | `piece`, `at` | A point on a vessel |
| Region | `piece`, `from`, `to` | A stretch of one piece, with `from` less than `to` |
| Target | `regions`, `structures` | Where a click counts: stretches of vessel and/or whole structures |
| View | `look_at`, `side` | What the camera should show |

**Source** is one of:

| `type` | Other fields | Shown to the student as |
| --- | --- | --- |
| `notes` | `file`, `page` | "Your notes, page 12" |
| `atlas` | `article`, `url` (or `null`) | The title of the page `url` links to, linked; the article's name when there is no link |
| `web` | `title`, `url` | The page's title, linked |
| `model` | none | "Measured on the model" |
| `tutor` | none | An amber pill with an exclamation mark, "Unverified", at the end of the statement; the list of sources spells it out: "Tutor's own knowledge, not checked against a source" |

`tutor` is for what the tutor says from what it knows of anatomy, with no text behind it. Nothing checks such a statement, so it is always labelled, and the summary lists it among the sources. The agent may use it in any part and in its answers, for what the notes and the atlas don't say; it is told to quote them where they do. One thing is checked: such a statement may not give a length, which has to be measured on the model.

`article` is a `key` in `assets/text/z_anatomy_articles.jsonl`, and `url` is that article's `source_url`. Several articles hold a whole page under one structure's name ("Left ventricle" is the page *Ventricle (heart)*, about both ventricles), so the browser names a source by its page, and the summary lists each page once.

**View** names what to look at, not where the camera is. `look_at` is a list of structure ids to frame. `side` is `anterior`, `posterior`, `left`, `right`, `superior`, `inferior`, or `null` to let the viewer pick a side from which they can be seen. The agent cannot know camera coordinates; the viewer can work them out.

## Parts

Every part has these fields:

| Field | Meaning |
| --- | --- |
| `id` | Unique within the session |
| `kind` | `demonstration`, `pulse`, `damage_slider`, `click_case`, `multiple_choice`, `scene` or `code_animation` |
| `title` | Shown above the part |
| `view` | A View |
| `hide` | What is hidden for this part, such as what is in the way. Each entry is a structure id, or a group id to hide everything in that group (`cardiac_veins`) |
| `statements` | Statements shown in order; may be empty except for a demonstration |

Each kind adds its own:

| Kind | Extra fields | What happens |
| --- | --- | --- |
| `demonstration` | `highlight`: structure ids | The model turns, hides and highlights: what is highlighted keeps its own colors and every other structure is washed out and see-through |
| `pulse` | `from`: Place; `to`: Place or `null` | A pulse runs from `from` to `to`. With `null` it spreads into every branch beyond `from`. The vessels on its route keep their own colors and every other structure is washed out and see-through, as for a demonstration's `highlight`; the pulse is a lighter shade of the blood the vessel carries |
| `damage_slider` | `track`: Region; `start_at`: distance; `zones`: list of `{regions, statement}` | The student drags a damage point along `track`. Everything beyond it greys out. The track's vessel and its branches keep their own colors and every other structure is washed out and see-through. A zone's statement shows while the point is inside that zone |
| `click_case` | `story`, `question`, `answer`, `feedback` | The student reads the story and clicks where the problem is |
| `multiple_choice` | `highlight`: structure ids (may be empty); `story`: text or `null`; `question`; `options`: 2 to 5 of `{text, correct, feedback}` | The student picks one answer and reads its feedback |
| `scene` | `beats`: 2 to 8 Beats | A short animation, played beat by beat: on its own, each beat for its `seconds`, or stepped through by hand. Not yet built by the agent |
| `code_animation` | `code`: JavaScript source, at most 40000 characters; `steps`: 2 to 12 of `{title, statements, seconds}`; `skills` (may be left out): a list of `{name, code}` | The browser runs the code, which animates the model. The student walks through the steps, each with its own reading. The agent may plan one in a session |

For a `click_case`:

- `answer` is a Target plus `tolerance`: how far past the end of a region a click still counts, in metres.
- `feedback.correct` and `feedback.wrong` are Statements.
- `feedback.near_misses` is a list of Targets, each with its own `statement`, for wrong places that deserve a specific explanation. A near miss may not overlap the answer.

For a `multiple_choice`:

- Exactly one option has `correct: true`, and no two options have the same text.
- `feedback` is a Statement: why that answer is right or wrong. It is shown once the student picks it.
- After two wrong picks, or once a wrong pick leaves only one option, the browser shows the answer. The backend counts the same way, so it can decide what comes next straight away.
- With `highlight`, the question is about what is marked ("Which artery is highlighted?"). This is how the student is asked to name a structure, so the viewer hides names on the model, labels and hover alike, until they have answered, as it does during a case. Without `highlight` the question is about something the model can't show, and the view is only a backdrop; its `side` may be `null`.
- `story`, like a case's, is an invented patient and has no source.

For a `scene`:

- `view` and `hide` are how it opens, and `statements` are read before the first beat.
- Each Beat is `{view, actions, statements, seconds}`. `view` is a View the camera moves to at the start of the beat, or `null` to stay. `actions` are at most 6 Actions. `statements` are at most 3 Statements. `seconds` (1 to 20) is how long the beat plays before the next, when the scene plays on its own. A beat must move the camera, do something or say something. The beats together last at most 90 s.
- Each Action has a `do` field:

  | `do` | Fields | Lasts |
  | --- | --- | --- |
  | `tint` | `structures`; `role`: `focus` (what the beat is about), `compare` (something set against it), `oxygen_poor` (blue) or `oxygen_rich` (red), for the blood it carries | until `untint` |
  | `untint` | `structures` | |
  | `fade` | `structures` (group ids allowed); `opacity`: 0 hides, 1 shows fully again, between is see-through | until another `fade` |
  | `label` | `structures` | until `unlabel` |
  | `unlabel` | `structures` | |
  | `ghost` | `opacity`: 0.05 to 0.6 | until `unghost` |
  | `unghost` | | |
  | `note` | `text`: at most 32 characters; `at`: Place, or `structure`: an id (exactly one, the other `null`) | this beat only |
  | `pulse` | `from`: Place; `to`: Place or `null`; `reverse`: true to run back toward `from` (default false) | this beat only |
  | `block` | `at`: Place. At most one in a beat | this beat only |

- While `ghost` is on, every structure the beat is not acting on is drawn see-through at its opacity, and gets no name label. Kept solid: what is tinted, labelled or noted, and the vessels the beat's pulses run through or its blockage greys out. A structure given its own opacity with `fade` keeps it.
- A note names a place or a direction ("from upper body"); the facts go in sourced statements.
- Centre lines run from a vessel's trunk to its branches, so in a vein, where blood flows toward the trunk, a pulse that follows the blood is `reverse`. A pulse on a vessel tinted `oxygen_rich` or `oxygen_poor` takes a lighter shade of that color.
- In a beat, fades happen first, so a beat can bring something back and tint it. Nothing may be tinted, labelled, pulsed or blocked while it is hidden, and a camera move must frame something that is not hidden. The backend checks this by playing the scene through (`backend/app/scene.py`).

For a `code_animation`:

- `view` and `hide` are how it opens. `statements` are an introduction, read above the steps, and may be empty.
- `steps` is what the student walks through, 2 to 12 of them. Each has a `title` of at most 60 characters, 1 to 4 `statements`, and `seconds` (2 to 30): how long it shows before the next when the animation plays on its own. What the animation shows is not checked against any source, so the facts go in these statements, each of which says where it came from. The student gets Back, Play or Pause, Next and a dot for each step, as for a scene; only the step showing is read. Pausing holds the animation on its step: what moves on the model keeps moving.
- `code` is the body of a function that is given `lumen`, `kit` (tested helpers built on `lumen`: routes along centre lines, streams of blood, the heartbeat, a table of steps; frontend/src/session/kit.ts and the animation guide in backend/app/animation_guide.py describe them) and `THREE` (the Three.js library). It sets the animation up and returns `{ enter(step) { ... }, update(t, dt) { ... } }`. `update` is called on every frame with the seconds since the start and since the last frame. `enter` is called when a step begins, with its number counted from 0. Either may be left out, and a bare function `(t, dt) => { ... }` is taken as `update`.
- `skills` is the code of the saved skills the animation's code calls, each `{name, code}`: `name` is a JavaScript name and `code` one function expression of at most 40000 characters. The code is given them as `skills.<name>(...)` next to `lumen`, `kit` and `THREE`. A skill sees `lumen`, `THREE` and the other skills, and nothing of the animation's own; an error thrown inside one starts with `skills.<name>:`. The part carries the code, not just the names, so it plays the same whatever happens to the library afterwards. A part that calls none leaves the field out or gives an empty list, and every part saved before there were skills has none. The backend fills it in (`_attach_skills` in `backend/app/agent.py`); the agent only writes `skills.<name>` in its code. Where skills come from: `backend/app/skills.py`.
- What the code sets up before it returns is the look every step starts from. Each time a step begins, forwards, backwards or by a jump, the model is put back to that look, every dot is hidden, and `enter` is called. So `enter` only says what its own step adds: what is named, captioned and brought out, and where the camera looks. Anything the code keeps in its own variables, or draws in `lumen.group`, is its own to reset.
- Everything is in the model's own frame: metres, x toward the patient's left, y up, z toward the front. The heart is about 0.12 m tall.
- The code changes the model only through `lumen`. Every change is undone when the part ends.

  | `lumen.` | What it does |
  | --- | --- |
  | `structures` | The id of every structure on the model |
  | `steps`, `step`, `stepTime` | How many steps the part has; the one showing, from 0; the seconds since it began |
  | `colors` | `oxygenRich`, `oxygenPoor`, `highlight`, `compare`, `damage`, `lost`: the colors the rest of the app uses |
  | `center(id)`, `bounds(id)` | A structure's middle; its box as `{min, max, center, size}` |
  | `pieces(id)`, `centerline(pieceOrStructureId)`, `pointAt(pieceId, metres)` | A vessel's centre-line pieces as `{id, length}`; the points along one piece; the point a distance along it. A chamber has no centre line |
  | `tint(ids, color)` | Tint structures; `null` takes the tint off |
  | `opacity(ids, value)` | 1 is solid, 0 hides, between is see-through |
  | `scale(ids, factor)` | Draw structures bigger or smaller around their middles, 0.2 to 3 |
  | `label(ids, shown)` | Show or stop showing name labels |
  | `note(text, where)` | Pin a caption of at most 32 characters to a structure id or a point; `null` removes it. At most 6 at once |
  | `camera(ids, side)` | Move the camera to frame structures |
  | `dots(count, {color, size})` | Small spheres to place each frame, such as particles of blood: `place(i, point, size)`, `color(i, color)`, `hide(i)`. At most 4000 in all |
  | `group` | A Three.js group in the model's frame, for anything else the code wants to draw. Removed when the part ends |

  `ids` is one id or a list, and may include group ids. A point is `[x, y, z]`.
- The format checks only the code's size: a mistake in it (code that does not parse, an id that is not on the model, an error thrown on a frame or on entering a step, frames that take too long) is found by running it. When that happens in the browser the animation stops, the model goes back to how the part opened, and the student sees the message above every step's reading, so the notes are not lost with the animation.
- Code the agent writes is run before the student gets it (`backend/app/trial.py`). Node runs the browser's own runner (`frontend/src/session/trial.ts`) with a viewer that draws nothing: the code is set up, every step is entered and played, and the steps are then visited out of order. An error, steps that all look alike, or dots drawn far from the model are sent back to the agent with the hand-in. This needs Node and `npm install` in `frontend/`; without them the trial is skipped with a warning in the backend's terminal. The agent's code may be at most 16,000 characters and may not name `window`, `document`, `fetch`, `import`, `require`, `process`, `eval`, `Function` or a timer.
- If an animation still stops in the browser during a session the agent is building, the browser reports the message with `POST /api/sessions/{id}/parts/{part_id}/repair`, the agent rewrites the part once, and the browser swaps it in and runs it. Meanwhile the student reads "The tutor is rewriting it". If the rewrite fails or stops too, the message stays with "Try again".
- **The code is not sandboxed**, in the browser or in the backend's trial, where it runs in Node with what the backend process may do. The names that reach the page, the network and the machine (`window`, `document`, `fetch`, `process`, `require` and so on) are hidden from it, and the agent's code is refused if it names them, which stops accidents but not code written to get round it. Only code from our own agent, or written by us, may be put in a session.

"Beyond" always means away from the trunk: the rest of the piece, and every branch that leaves after that point. In an artery this is what a blockage cuts off.

## What the backend sends

**At the start**

| Field | Meaning |
| --- | --- |
| `format` | `"lumen.session/0.1"` |
| `session_id` | Used in every later request |
| `region` | The region the session is on, `"heart"` |
| `request` | What the student asked, as understood |
| `scope` | `can_show` and `words_only`: lists of short sentences on what the model can show and what can only be explained |
| `plan` | List of `{part_id, title, kind}`, in order |

**An empty plan means exploring.** When the student's first message is a question rather than a request to be taught or tested ("how does blood flow in the aorta?"), the tutor answers it: the start fields come with `plan: []` and `answer: {statements, point_to}`. The student goes on asking with `/chat`, and the tutor fills the plan only if they ask for a session. An empty `request` opens the model to explore straight away, with no call to Claude and no `answer`; its `request` is then "Explore the heart". `answer` is left out when there is none. A recorded session always has a plan.

**Or, instead, a question.** When the tutor can't tell what to cover (for example "help me with my exam" and no notes), its first reply is a question in place of `scope` and `plan`: `format`, `session_id`, `region`, `request` and `question`, which is `{text, options}`. `options` holds three answers the student can pick with one click (two if only two fit, never more than three). The browser shows them as buttons and adds "Other" after them, which opens a box where the student types an answer of their own; the tutor never sends an "Other" itself. A typed answer and a picked one go back the same way. The student answers with `/reply`, and the reply to that is the start fields above or another question. The tutor asks at most two questions before it must plan. The sample never asks.

**During the session**, the student can say something at any time (`/chat`). The tutor answers with sourced statements, may point to structures, and may replace the parts not yet sent with new ones, for example when the student asks for another topic.

**For each part:** one part, in the shape above. The plan may be sent again if it changed.

**At the end:** `summary`, with `solid` and `shaky` (lists of short phrases, each naming a topic; a topic is in one list only, and `shaky` is empty when nothing went wrong) and `sources` (every source used). The browser offers a new session on the `shaky` topics.

A **recorded session** is all of this in one file: the start fields, plus `parts` (the list of parts) and `summary`. The sample is one. The player can run a recorded session with no backend, which is what "Play the built-in sample instead" does when the backend can't be reached.

## What the browser sends

**At the start:** the student's request as text, and optionally their notes as a PDF.

**After each pick on a multiple-choice question:** `part_id`, `attempt`, `choice` (which option, counted from 0 in the order the part lists them), `correct` (the browser's grading) and `seconds`.

**After each click on a case:**

| Field | Meaning |
| --- | --- |
| `part_id` | Which case |
| `attempt` | 1 for the first try |
| `structure_id` | What was clicked |
| `point` | The exact point, `[x, y, z]` in the model's frame |
| `piece`, `at` | Where on the vessel; both `null` if the click was not on a vessel |
| `correct` | The browser's grading |
| `seconds` | Time from the case appearing to the click |

## How a click is graded

A click is correct if either holds:

- its `piece` matches a region of the answer and its `at` lies between `from - tolerance` and `to + tolerance`;
- its structure is in the answer's `structures`.

If it is not correct, the first near miss that contains it supplies the feedback; otherwise `feedback.wrong` does.

## What the check catches

`checkSession` in `format.ts` returns every problem it finds, each with the path to the field. It checks:

- the shape of every field;
- that every structure id, group id and piece id exists on the loaded model;
- that every distance lies on its piece, and every region runs forwards;
- that a pulse's end lies beyond its start;
- that a slider starts on its track;
- that a case has an answer, and no near miss overlaps it;
- that a multiple-choice question has two to five options, all different, exactly one of them right;
- that plan items point to real parts of the same kind, and part ids are unique.

It does **not** check that an article exists (the articles file is not loaded in the browser), that a case has only one defensible answer, that the anatomy is right, or that the thing a part talks about can be seen in its view. Those are for the backend and the agent's own checks.

## Requests

Built on the backend in `backend/app/sessions.py`. A session's parts come from one of two places, set by `SESSION_SOURCE` in `.env`: `sample` (the default) hands out the hand-written sample part by part, and `agent` has the session agent build them with Claude. The requests and replies are the same either way. All bodies are JSON.

| Request | Body | Reply |
| --- | --- | --- |
| `POST /api/sessions` | `request` (what the student asked for), `notes`: `null`, or `{filename, data}` with the PDF base64-encoded, optionally `progress_key`: any string the browser makes up, to ask about progress before the session has an id, and optionally `learner_id`: the browser's own random id (8 to 64 letters, digits, `-` or `_`), so the tutor remembers this student across sessions. Optionally `mode`: `teach` (the default), `quiz` or `exam`, and `length`: `short`, `standard` (the default) or `long`, which together set how many parts the plan has (`PLAN_SIZES` in `backend/app/agent.py`). Optionally `selected`: structure ids selected on the model when the student asked, so the tutor knows what "this" in the request means; ids the model doesn't have are dropped, and with an empty `request` it is ignored | The start fields |
| `POST /api/sessions/{id}/reply` | `text`: the student's answer to the tutor's question | The start fields, or another question. A 409 if the tutor isn't waiting for an answer |
| `POST /api/sessions/{id}/chat` | `text`; `selected`: structure ids selected on the model; `part_id`: the part on screen, or `null`; `step` (optional): the step of the code animation on screen the question is asked from, counted from 0, whose title and notes the tutor is then told; the box shows it and the student can take it off | `{statements, point_to, plan, plan_changed}`: the tutor's answer as sourced Statements, structure ids for the browser to select, and the current plan. A 409 before the plan, or from the sample |
| `POST /api/sessions/{id}/next` | None | `{part, plan, done}`: the next part and the current plan, or `part: null` with `done: true` when there are no more. The browser sends `{have, poll: true}`: how many parts it holds, and that it will ask again when answered `pending: true`, which comes after 20 s if the part is still being built |
| `POST /api/sessions/{id}/answers` | An answer, as above: a click or a pick | `{plan}`: the current plan, which the agent may have changed |
| `POST /api/sessions/{id}/parts/{part_id}/repair` | `error`: what the browser's runner said when a code animation stopped | `{part}`: the same part with its code rewritten by the agent. A 409 if the part is not an animation this session has sent, it was already rewritten once, or the session is the sample; a 502 with the reason if the rewrite failed |
| `POST /api/sessions/{id}/finish` | None | The summary |
| `GET /api/sessions/{id}` | None | What the backend holds: the request, where its parts come from, the notes' file name and size, how many parts were sent, every answer, any parts the agent gave up on, how many requests and tokens the session has used, and `timings`: for each recent request to Claude, its task, how long Claude took, how long the backend's own work on the reply took, and what came of it (lookups, a hand-in accepted or rejected). For checking, not for the student |
| `GET /api/sessions/progress/{key}` | None | `{working}`: what the tutor is doing now, each `{stage, doing, detail, seconds}`, e.g. doing "Building “Name the artery”" and detail "Reading the atlas page on Ventricle (heart)". `key` is a session id, or the `progress_key` of a start still running. Empty when nothing is under way or the key is unknown. The browser asks every second while it waits |
| `GET /api/learners/{learner_id}` | None | What the tutor remembers about this learner: `sessions`, `misses` (each case or question they got wrong, with their wrong picks, the answer in words and whether they solved it), `topics` (the latest solid or shaky verdict on each summary topic), and `told_to_tutor`: the text the agent is given when a new session starts. For checking and the demo |
| `DELETE /api/learners/{learner_id}` | None | 204. Forgets it all; past sessions stay but are no longer read |
| `GET /api/tutor` | None | `{source}`: `sample` or `agent`, so the app can tell the student what to expect |

- `next` gets a 409 while the tutor is waiting for an answer to its question.
- An unknown session id gets a 404. Sessions are saved to `data/lumen.db` after every request that changes them, so they survive a restart and can be carried on another day. One left untouched for 30 days (`SESSION_DAYS`) is deleted. A session saved in a format this backend can no longer read gets a 410.
- Parts being built ahead of the student are not saved; after a restart the next part is built when it is asked for, so that one takes longer. The PDF of notes is not kept either: only the facts read from it, and the text of each page so the agent can search and quote them later. The pages are saved once, in their own row (the store's `notes` table), not with every save of the session.
- A session nobody has asked about for 30 minutes is let go of from memory and loaded from the store when next asked for; one holding parts built ahead of the student is kept 6 hours, and one a request or builder is working on is never let go of. At most 100 are held.
- `finish` keeps the summary: asking again returns it without calling Claude.
- With a `learner_id`, every wrong answer and each summary's topics are added to that learner's memory (`backend/app/learners.py`), in sample sessions too. A new agent session takes what is remembered once, when it starts, and plans with it. The memory is kept for 180 days after the learner's last change (`LEARNER_DAYS`). If it can't be saved, the session carries on without it.
- When the agent or the Claude API fails, the reply is a 502 with the reason in words. The browser shows it and offers to try again.
- Notes must be a PDF of at most 20 MB; anything else gets a 422 or a 413.
- An answer must be for a case or question the session has already been sent, and a pick must name one of the question's options, or it gets a 422. After a case or question with a wrong answer, the agent may add one part before the rest: never after a part it added itself, and at most two in a session. After the plan's last part the browser calls `next` once more before `finish` when that part was answered wrong, and gets the added part or `part: null`. A question's options are shuffled before it is sent, so `choice` counts in the shuffled order. It decides as soon as the right answer arrives, and builds that part straight away, so it is ready when the student asks for the next part; if the answer was shown or skipped instead, it decides when `next` is called.
- The backend's models (`backend/app/session_schemas.py`) check shape. `backend/app/session_check.py` checks that every id, piece and distance exists on the model, as the browser does, and also that each atlas source names a real article with its own link, which the browser cannot do. The agent runs it on every part it builds, before the part can be sent.

The notes travel as base64 inside JSON, not as a file upload, so the backend needs no extra package and the body is already in the form the Claude API takes a PDF in.

## About the sample

`assets/fixtures/sessions/coronary_arteries.json` was written by hand to exercise the format: one part of each kind on the coronary arteries. Its statements cite real atlas articles, and its distances were measured on the model (the first septal branch leaves the anterior interventricular artery at 46.5 mm). Its views and `hide` lists were chosen by testing in the viewer which side shows each artery. It has **not** been reviewed by anyone with medical training and is not teaching material.

## Open questions

- **Whether a part's subject can be seen** is not guaranteed by the format. Playing the sample showed it: from the front, the first 46 mm of the anterior interventricular artery is behind the left atrium and the right ventricle, so the case's answer could not be clicked. The backend now sees to it before a part is sent: `choose_view` in `backend/app/measure.py` casts sight lines through the shapes from where the viewer's camera would stand, and picks the side and what to hide so enough of the subject shows (90% of a case's answer, 60% of a slider's track, half a pulse's route, 30% of what a demonstration highlights). Every part the agent sends has a `side`. It answers for the part's opening view, not for every angle the student could turn to.

- **Talking mid-session** goes through `/chat`. The tutor answers with statements checked like a part's, and when the student asks to go another way it replaces every part not yet given. Its answer can select structures but can't yet move the camera, hide things or run a pulse.
- **Notes sources** need the backend to say how a page is identified when the upload is slides rather than pages.
- **Painting in a demonstration.** A demonstration can highlight whole structures only. Marking a stretch of a vessel in one would need a `marks` field.
- **Whether the correct region should reach the browser at all.** Sending it lets the browser grade instantly, and also lets a curious student find it in the page. For a study tool that seems acceptable.
