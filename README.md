<div align="center">

# 🫀 Lumen

### An agentic 3D anatomy tutor

**Type one sentence. A Claude agent plans and builds a study session on a 3D model of the heart: demonstrations, coded animations, patient cases and quizzes. Code checks every fact and every part before the student sees it.**

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React_19-20232A?logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![Three.js](https://img.shields.io/badge/Three.js-000000?logo=threedotjs&logoColor=white)
![Claude](https://img.shields.io/badge/Claude_Opus_5.5-tool_use-D97757?logo=anthropic&logoColor=white)
![Tests](https://img.shields.io/badge/tests-844_passing-2EA44F)

[**▶ Watch the demo (4:46)**](https://drive.google.com/file/d/1Nc6MELOPEQ_9ppUvsSU7ArJ3QnhU28zC/view?usp=sharing) · [How it works](#-how-it-works) · [Results](#-results) · [Run it](#-run-it-locally)

<img src="docs/images/demo.gif" alt="Lumen playing a coded animation of blood moving through the heart, step by step, with sourced notes beside the 3D model" width="100%">

<sub>A coded animation the agent wrote for this session: blood moves chamber by chamber while each step's notes cite the atlas.</sub>

</div>

---

## 💡 Why Lumen

Anatomy is spatial, but studying it is mostly flat. Students taught with 3D visualisation score better on spatial anatomy than those taught other ways (d = 0.50 across 36 studies; [Yammine & Violato, 2015](https://pubmed.ncbi.nlm.nih.gov/25557582/)).

We first tried studying the heart with Claude alone. It worked, but each time we had to write a long prompt, wait several minutes while it built a web page from scratch, and paste a screenshot whenever we wanted to ask about one part. Lumen is the tutor around the model instead:

| | Asking a general agent | Lumen |
|---|---|---|
| **Start** | A detailed prompt, then a page built from scratch | One sentence, on a 3D viewer that is already there |
| **Stuck on something** | Go back, describe where you are, wait for a rewrite | Click the structure and ask; the tutor knows which step is on screen |
| **Facts** | Whatever the model writes | Every quote matched word for word to its source, or marked *Unverified* |
| **Movement** | A still model | Animations written as code, run before the student sees them |
| **Next time** | Starts from nothing | Remembers your mistakes and plans the next session around them |

---

## ✨ What a session looks like

<table>
<tr>
<td width="50%"><img src="docs/images/start.jpg" alt="Start screen with mode, length and a reminder of an earlier mistake"></td>
<td width="50%"><img src="docs/images/animation.jpg" alt="A coded animation, step 3 of 7, with sourced and unverified notes"></td>
</tr>
<tr>
<td><b>1. Ask.</b> Pick <i>Teach me</i>, <i>Quiz me</i> or <i>Exam practice</i> and a length, then type a request or speak it. The start screen remembers what you got wrong last time.</td>
<td><b>2. Learn on the model.</b> The agent plans 2 to 12 parts, by mode and length, and builds them ahead while you work. Every statement carries an atlas link or an <i>Unverified</i> tag.</td>
</tr>
<tr>
<td><img src="docs/images/ask-mid-step.jpg" alt="Asking 'idk what this is doing here' about a selected valve leaflet mid-animation"></td>
<td><img src="docs/images/click-case.jpg" alt="A patient case: click where the catheter tip lies"></td>
</tr>
<tr>
<td><b>3. Point and ask.</b> Click a structure, even mid-animation, and ask about "this". The selection and the step on screen go with the question, so no screenshot is needed.</td>
<td><b>4. Reason with cases.</b> A short patient story, then "click where the problem is". The browser grades the exact place clicked on the model.</td>
</tr>
<tr>
<td><img src="docs/images/question.jpg" alt="A multiple-choice question about a highlighted valve with feedback"></td>
<td><img src="docs/images/summary.jpg" alt="Session summary with score, solid and shaky topics, and sources"></td>
</tr>
<tr>
<td><b>5. Get tested.</b> Questions with feedback on each wrong pick. After a wrong answer, the tutor may add a part aimed at that mistake.</td>
<td><b>6. Review.</b> A summary of what was solid and what needs another look, every source used, and one click to start a session on the shaky topics.</td>
</tr>
</table>

### The six kinds of part

| Kind | What the student does |
|---|---|
| 🔦 **Demonstration** | Reads sourced statements while the camera frames, hides and tints structures |
| 💓 **Pulse** | Watches a pulse travel along a vessel or spread into its branches |
| 🎚️ **Damage slider** | Drags a blockage along an artery and sees everything beyond it lose supply |
| 🎬 **Code animation** | Steps through an animation the agent wrote in JavaScript: blood as moving dots, chambers squeezing, valves opening |
| 🩺 **Click case** | Reads an invented patient's story and clicks where the problem is |
| ❓ **Multiple choice** | Picks an answer, optionally after a patient story or about a highlighted structure |

### Example requests

```text
Show me how blood flows through the heart, chamber by chamber
Prepare me on the blood supply of the heart
What happens when the LAD is blocked?
Quiz me on the chambers of the heart
I have a cardio exam tomorrow          ← vague: the tutor asks a question first
```

Requests can come with a PDF of lecture notes; the agent searches it and quotes it like the atlas.

---

## 🏗 How it works

### System overview

```mermaid
flowchart TB
    subgraph Browser["🖥 Browser · React + Three.js"]
        UI["Thread & controls<br/>request · answers · chat · voice"]
        Stage["3D stage<br/>camera · hiding · tints<br/>pulses · animations · grading"]
        UI --> Stage
    end

    subgraph Backend["⚙️ Backend · FastAPI"]
        Routes["/api/sessions<br/>start · next · answers · chat"]
        Session["Session tutor<br/>builds 2 parts ahead<br/>adds parts after mistakes"]
        Agent["🤖 Claude agent<br/>tool-use loop"]
        Checks["✅ Checks<br/>sources · format · geometry<br/>trial run · critic"]
        Store[("SQLite<br/>sessions · learners")]
        Routes --> Session --> Agent
        Agent -- "hand in a part" --> Checks
        Checks -- "problems: fix and resend" --> Agent
        Checks -- "accepted" --> Session
        Session --> Store
    end

    subgraph Knowledge["📚 What the agent can look up"]
        Model["3D heart model<br/>41 structures · centre lines"]
        Atlas["Anatomy atlas<br/>3,821 articles"]
        Notes["Student's notes<br/>(PDF)"]
    end

    UI -- "request · answers · chat" --> Routes
    Routes -- "plan · parts · summary" --> UI
    Agent -- "lookup tools" --> Knowledge
```

### One part, from request to screen

Every piece of work (the plan, each part, a chat answer, the summary) is a short tool-use loop. The agent looks things up, hands in its result through a submit tool, and the harness either accepts it or sends back the exact problems.

```mermaid
sequenceDiagram
    autonumber
    participant S as Student
    participant B as Backend
    participant C as Claude agent
    participant K as Checks

    S->>B: "Show me how blood flows through the heart"
    B->>C: plan this session
    C->>C: describe, branches_of, search_articles…
    C->>B: submit_plan (3 parts)
    B-->>S: plan on screen (~35 s)
    par built ahead, in parallel
        B->>C: build part 1
    and
        B->>C: build part 2
    end
    C->>K: submit_code_animation
    K-->>C: ✗ problems, e.g. a quote not in its source
    C->>K: resubmit
    K-->>B: ✓ accepted
    B-->>S: part 1 (~79 s), part 2 ready before it's reached
    S->>B: clicks a valve, asks "idk what this is doing here"
    B->>C: question + selected structure + step on screen
    C-->>S: sourced answer, "Show on model"
```

### The check chain

Plain code, not the model, decides what reaches the student. A part is handed in at most 4 times; one that never passes is dropped rather than shown.

```mermaid
flowchart LR
    H["Agent hands in<br/>a part"] --> Src["📖 Sources<br/>every quote appears<br/>word for word"]
    Src --> Fmt["🧩 Format & geometry<br/>ids exist · subject visible<br/>no answer giveaways"]
    Fmt --> Trial["▶️ Trial run<br/>animation code runs<br/>every step in Node"]
    Trial --> Critic["🔍 Critic (optional)<br/>a second Claude checks<br/>the animation shows its notes"]
    Critic --> OK(["✅ Student"])
    Src -. "✗ exact problems" .-> H
    Fmt -. "✗" .-> H
    Trial -. "✗" .-> H
    Critic -. "✗ once" .-> H
```

### Who decides what

| 🤖 The agent decides | 🛡 The harness guarantees |
|---|---|
| What to teach, in what order, in which kind of part | Every structure, vessel piece and distance exists on the model |
| What each statement says, and which source backs it | Every atlas or notes quote appears word for word in its source, or the statement is marked *Unverified* |
| What to show, hide and highlight | What a part highlights can actually be seen from the camera's side |
| The cases, questions, answers and feedback | A question has one right answer and its wording doesn't give it away |
| What an animation draws, as JavaScript | The animation's code runs through every step before the student sees it |
| Whether to add a part after a wrong answer | At most 2 added parts a session, never after an added part |

### The agent's tools

| Lookup | What it answers |
|---|---|
| `describe` | What a structure is, what it sits inside, its atlas article, and for a vessel its centre-line pieces and lengths |
| `branches_of` · `beyond` · `route` | A vessel's branches, what a blockage at a point cuts off, the route between two points, all measured on the model |
| `find_view` | Which side a set of structures can be seen from, and what must be hidden |
| `search_articles` · `read_article` | The anatomy atlas |
| `search_notes` · `read_notes_page` | The student's uploaded notes, page by page |
| `read_skill` | A function a past animation saved (only with skills on) |

Submit tools hand in the plan, a question for the student, each kind of part, chat answers, the decision after a wrong answer, and the summary.

### Two experimental features (off by default)

- **🧠 Skill library** (`ANIMATION_SKILLS=true`): functions from animations that passed are saved and offered to later builds, with no person approving them. Inspired by [Voyager](https://arxiv.org/abs/2305.16291).
- **🔍 Animation critic** (`ANIMATION_CRITIC=true`): code that runs can still show the wrong thing, such as blood flowing backward. A second Claude reads a written record of what the animation did, beside its notes, and every complaint must quote that record.

Both stay off by default because the evaluation below said so.

---

## 📊 Results

All runs are small, so read them as leads rather than proof.

### Lumen against Claude Code on the same task

Same model (Claude Opus 5.5, high effort), same task: walk through blood flow on the heart model, then quiz on it. Claude Code was given a detailed paragraph; Lumen one sentence.

| | Claude Code desktop | **Lumen** |
|---|---|---|
| First teaching content | 6 min 22 s | **79 s** |
| Animation / page ready | 9 min 15 s | **~3 min 40 s** |
| Cost (API list prices) | ≈ $3.91 | **$1.41** for a 5-part session |
| Movement | None: a still model | Coded animation of blood moving |
| Facts | Its own web checks, sources cited | Matched to the atlas by code, or marked *Unverified* |

### Pilot: three full sessions with simulated students

| Parts dropped | Statements with a source | Questions correct (LLM judge) | Median cost |
|:---:|:---:|:---:|:---:|
| **0** (5 send-backs, all fixed) | **76 / 76** | **15 / 15** | **$0.94** |

To fix: 4 of 15 questions gave the answer away through titles or wording.

### Skill library: 24 animation builds

| | Without skills | With skills |
|---|:---:|:---:|
| Finished | 12 / 12 | 12 / 12 |
| Passed on the first try | **11 / 12** | 9 / 12 |
| Median build time | 173 s | **158 s** |
| Median code length | 7,524 chars | **5,585 chars** |
| Median cost per build | $0.56 | **$0.50** |

Shorter, faster and cheaper, but less reliable, so it stays off.

### Critic: six topics held back until its rules were frozen

| Deliberately broken copies caught | Its failures on real animations that were right |
|:---:|:---:|
| **18 / 19** | **at most 1 / 3** |

It catches gross breaks, but a wrong send-back costs the student about 3 minutes, so it stays off. It did find one real bug: the computed centre of the left atrium sat inside the ventricle (now fixed).

**Not measured yet:** whether students learn more. Every evaluation used a simulated student.

---

## 🚀 Run it locally

**Needs:** Python 3.11+, Node.js 22+, and an [Anthropic API key](https://console.anthropic.com/) for live sessions. Without a key, the app plays a free recorded sample session.

```bash
git clone https://github.com/Saniiyaa59/lumen-anatomy.git
cd lumen-anatomy
cp .env.example .env
```

**Backend** (http://localhost:8000):

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m uvicorn app.main:app --reload --port 8000
```

**Frontend** (http://localhost:5173), in a second terminal:

```bash
cd frontend
npm install
npm run dev
```

**Have Claude build the sessions:** set these in `.env` and restart the backend. Each session then costs API credit (about $1).

```bash
ANTHROPIC_API_KEY=sk-ant-...
SESSION_SOURCE=agent
```

<details>
<summary><b>⚙️ All settings</b></summary>

| Setting | Default | What it does |
|---|---|---|
| `SESSION_SOURCE` | `sample` | `agent` for live sessions, `sample` for the free recorded one |
| `LLM_MODEL` · `LLM_EFFORT` | `claude-opus-5-5` | The model for every task |
| `ANIMATION_SKILLS` | off | Save and reuse animation functions |
| `ANIMATION_CRITIC` · `CRITIC_MODEL` | off | Second-reader check on animations |
| `WHISPER_MODEL` | `small` | Local speech-to-text for voice input |
| `KOKORO_DIR` | `data/kokoro` | Local text-to-speech voice (downloaded on first use) |
| `SESSIONS_DB` · `SESSION_DAYS` | `data/lumen.db` · 30 | Where sessions are saved, and for how long |

Every setting is described in [`.env.example`](.env.example) and [`docs/dev_setup.md`](docs/dev_setup.md). To put Lumen on the internet, see [`docs/deploy.md`](docs/deploy.md).

</details>

<details>
<summary><b>🧪 Tests and scripts</b></summary>

The tests never call Claude: the agent is driven by scripted replies.

```bash
cd backend && .venv/bin/python -m pytest -q          # 550 tests
cd frontend && npx vitest run && npx tsc -b --noEmit  # 294 tests
```

Try the agent without the app (these spend API credit):

```bash
cd backend
python -m scripts.try_agent "Prepare me on the blood supply of the heart" --wrong
python -m scripts.try_animation "Watch: blood through the left side of the heart" "Follow blood from the pulmonary veins to the aorta."
```

The evaluations live in [`backend/evaluation/`](backend/evaluation/) and say what a run would cost before spending anything.

</details>

---

## 🗂 Repository layout

```text
lumen-anatomy/
├── backend/
│   ├── app/
│   │   ├── sessions.py        # API routes, session tutor, building ahead
│   │   ├── agent.py           # prompts and the tool-use loop
│   │   ├── agent_tools.py     # lookup and submit tool definitions
│   │   ├── session_check.py   # format, giveaway and visibility checks
│   │   ├── measure.py         # geometry on the model's centre lines
│   │   ├── trial.py           # runs animation code in Node
│   │   ├── critic.py · trace.py   # the optional animation critic
│   │   ├── skills.py          # the optional skill library
│   │   ├── learners.py        # memory of each learner's mistakes
│   │   └── speech.py          # local Whisper and Kokoro voice
│   ├── evaluation/            # pilot, baselines, animations, critic
│   └── tests/
├── frontend/src/
│   ├── viewer/                # Three.js scene
│   ├── session/               # player, live client, grading, stage
│   ├── ui/                    # thread, structures panel, history
│   └── voice/                 # recording and read-aloud
├── assets/                    # heart model, structures, centre lines, atlas
└── docs/                      # session format, decisions, setup, attribution
```

## 🧰 Tech stack

| Layer | Tools |
|---|---|
| Frontend | React 19, TypeScript, Three.js, Vite, Vitest |
| Backend | Python, FastAPI, Pydantic v2, SQLite |
| Agent | Anthropic Claude (Opus 5.5) with tool use |
| Geometry | trimesh, rtree, numpy for visibility and measurements on the model |
| Sources | Z-Anatomy atlas articles, student PDFs via pypdf |
| Voice | faster-whisper (speech-to-text) and Kokoro (text-to-speech), both run locally |

Design choices and their reasons are logged in [`docs/decisions.md`](docs/decisions.md); the session format and every endpoint are in [`docs/session_format.md`](docs/session_format.md).

---

## 👥 Team

Built by **Saniya Sekhon** and **Hanna Samuel Tadesse** for CS598 Agentic AI at Boston University, Fall 2026.

## 📜 Attribution

- **3D model:** [Z-Anatomy](https://www.z-anatomy.com/), derived from BodyParts3D (CC BY-SA 4.0). See [`docs/attribution.md`](docs/attribution.md).
- **Atlas text:** Z-Anatomy description articles, mostly extracts of English Wikipedia (CC BY-SA 4.0). The app links each one's source.
- **Ideas:** pointing and asking draws on DirectGPT (Masson et al., CHI 2024); the skill library on Voyager (Wang et al., 2023).

> ⚕️ Lumen is an educational prototype. It does not give medical advice.
