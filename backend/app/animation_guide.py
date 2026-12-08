"""What the agent is told when it is asked to write a code animation.

It is given only with that task, not in the instructions every request carries: it
is long, and the other kinds of part have no use for it. `EXAMPLE` and `RAW_EXAMPLE`
are run through the trial in the tests (backend/tests/test_trial.py), so the code the
agent learns from is code that works.

There are two versions, chosen by the `animation_kit` setting (app/config.py): `GUIDE`
teaches `kit`, the tested helpers in frontend/src/session/kit.ts, and `RAW_GUIDE` is the
guide from before them, with `lumen` alone. Both run on the same runtime, which always
has `kit`; only what the agent is told differs, so the two can be compared
(backend/evaluation/animations.py).

A third, `SKILLS_GUIDE`, is given when the `animation_skills` setting is on: `lumen` alone
again, and `skills`, the functions the agent itself wrote for earlier animations and
kept (app/skills.py). It says how to call them and how to save a new one; the list of
the skills there are is added after it for each animation.

The tables of `kit` and `lumen` must say what frontend/src/session/kit.ts and animation.ts do.
"""

from app.skills import MAX_DESCRIPTION_CHARS, MAX_EXAMPLES, MAX_NEW_SKILLS, MAX_SKILL_CHARS, MIN_EXAMPLES
from app.session_schemas import MAX_CODE_CHARS, MAX_STEP_SECONDS, MAX_STEP_STATEMENTS, MAX_STEP_TITLE_CHARS, MAX_STEPS, MIN_STEP_SECONDS, MIN_STEPS

# The agent's reply has to hold the code and everything else it hands in, so its code may not be as long as the format allows.
MAX_AGENT_CODE_CHARS = 16_000

EXAMPLE_STEPS = 3
# The example in the guide that teaches `kit`.
EXAMPLE = """\
// Blood leaving the left ventricle through the aorta, in three steps.
const WAY = ["left_ventricle", "ascending_aorta", "aortic_arch"];

// The look every step starts from: walls see-through so the blood shows, the way out tinted.
kit.seeThrough({ path: WAY, tint: lumen.colors.oxygenRich });

// The path, from the middle of the ventricle up the ascending aorta and round the arch.
// Inside the chamber it is a sketch; along the vessels it follows their measured centre lines.
const path = kit.route(WAY);
const valve = path.span("ascending_aorta")[0];
const bend = path.span("aortic_arch")[0];

// The blood: darker than the tint of what it runs in, spread across the stream.
const blood = kit.stream(path, { color: lumen.colors.oxygenRich });

// One entry for each step of the part, in the same order: what is brought out and named,
// a caption, the camera, and the stretch of the path that carries blood.
const steps = kit.steps([
  { show: ["left_ventricle"], note: ["squeezes", "left_ventricle"], camera: WAY, span: [0, valve] },
  { show: ["ascending_aorta"], note: ["aortic valve", path.at(valve)], camera: WAY, span: [0, bend] },
  { show: ["aortic_arch"], note: ["to the body", path.at(1)], camera: WAY, span: [valve, 1] },
]);

return {
  enter: steps.enter,
  update(t, dt) {
    // The ventricle squeezes once a beat, and the blood surges while it does.
    const beat = kit.heartbeat(t);
    kit.pump("left_ventricle", beat.squeeze);
    const [from, to] = steps.current().span;
    // The blood of a new step grows in over half a second.
    blood.draw(dt, { from, to, surge: beat.squeeze, grow: kit.ramp(lumen.stepTime) });
  },
};
"""

# The example in the guide without `kit`: the same animation, written with `lumen` alone.
RAW_EXAMPLE = """\
// Blood leaving the left ventricle through the aorta, in three steps.
const V = (p) => new THREE.Vector3(p[0], p[1], p[2]);
// A centre line may be stored from either end: turn it so that it starts nearest `from`.
const startingNear = (points, from) => (points[0].distanceTo(from) <= points[points.length - 1].distanceTo(from) ? points : points.slice().reverse());

// The look every step starts from: walls see-through so the blood shows, the way out tinted.
const WAY = ["left_ventricle", "ascending_aorta", "aortic_arch"];
lumen.opacity(lumen.structures, 0.12);
lumen.opacity(WAY, 0.3);
lumen.tint(WAY, lumen.colors.oxygenRich);

// The path: from the middle of the ventricle, up the ascending aorta and round the arch.
// Inside the chamber it is a sketch; along the vessels it follows their measured centre lines.
const ventricle = V(lumen.center("left_ventricle"));
const ascending = startingNear(lumen.centerline("ascending_aorta").map(V), ventricle);
const arch = startingNear(lumen.centerline("aortic_arch").map(V), ascending[ascending.length - 1]);
const path = new THREE.CatmullRomCurve3([ventricle, ...ascending, ...arch], false, "centripetal");
// How far along the path, from 0 to 1, it passes nearest a point.
const along = (point) => {
  let best = 0;
  let nearest = Infinity;
  for (let i = 0; i <= 200; i++) {
    const distance = path.getPointAt(i / 200).distanceToSquared(point);
    if (distance < nearest) { nearest = distance; best = i / 200; }
  }
  return best;
};
const valve = along(ascending[0]);
const bend = along(arch[0]);

// One entry for each step of the part, in the same order: the stretch of the path that
// carries blood, what is brought out and named, and a caption.
const STEPS = [
  { from: 0, to: valve, show: ["left_ventricle"], note: ["squeezes", ventricle] },
  { from: 0, to: bend, show: ["ascending_aorta"], note: ["aortic valve", ascending[0]] },
  { from: valve, to: 1, show: ["aortic_arch"], note: ["to the body", arch[arch.length - 1]] },
];

// The blood: darker than the tint of what it runs in, so it shows against it.
const COUNT = 240;
const RADIUS = 0.0013;
const blood = lumen.dots(COUNT, { color: new THREE.Color(lumen.colors.oxygenRich).multiplyScalar(0.5), size: RADIUS });
// Each dot keeps its own place across the stream, so the blood has width instead of running
// in single file. The width stays under the radius of the narrowest vessel on the path.
const WIDTH = 0.005;
const across = [];
for (let i = 0; i < COUNT; i++) across.push(new THREE.Vector3().randomDirection().multiplyScalar(WIDTH * Math.cbrt(Math.random())));
const at = new THREE.Vector3();
let flow = 0;

return {
  enter(step) {
    const shown = STEPS[step];
    // Brought out a little, and still see-through enough for the blood inside to show.
    lumen.opacity(shown.show, 0.4);
    lumen.label(shown.show);
    lumen.note(shown.note[0], shown.note[1].toArray());
    lumen.camera(WAY);
  },
  update(t, dt) {
    const shown = STEPS[lumen.step];
    // One beat every 1.6 s: the ventricle squeezes, and the blood surges while it does.
    const beat = (t % 1.6) / 1.6;
    const squeeze = beat < 0.4 ? Math.sin((Math.PI * beat) / 0.4) : 0;
    lumen.scale("left_ventricle", 1 - 0.08 * squeeze);
    flow += dt * (0.05 + 0.3 * squeeze);
    for (let i = 0; i < COUNT; i++) {
      const u = (i / COUNT + flow) % 1;
      if (u < shown.from || u > shown.to) { blood.hide(i); continue; }
      path.getPointAt(u, at).add(across[i]);
      // The blood of a new step grows in over half a second.
      blood.place(i, [at.x, at.y, at.z], RADIUS * Math.min(1, 2 * lumen.stepTime));
    }
  },
};
"""

KIT_SECTION = f"""## `kit`

Helpers for what nearly every animation needs, built on `lumen` and tested: a path through the structures blood passes, a stream of blood along it, the heartbeat, and a table of what each step shows. Use them where they fit, as the example does, and `lumen` for anything they don't do. Every place `u` along a route runs from 0 at its first stop to 1 at its last. A mistake throws an error that names the helper.

- `kit.route(stops)`: one path through `stops`, in the order the blood passes them. A stop is a structure id, a centre-line piece id or a point. A vessel adds its centre line (its first piece), turned to run on from the stop before it, so you don't work out which end is which; a chamber or another surface adds its middle. Returns a route:
  - `route.point(u, out?)`: the point as a `THREE.Vector3` (into `out` if given, which `update` should do); `route.at(u)`: the same as `[x, y, z]`, for `lumen.note`.
  - `route.span(stop)`: `[from, to]`, the stretch spent in that stop; for a chamber, from halfway from the stop before to halfway to the stop after.
  - `route.nearest(idOrPoint)`: where the route passes closest. `route.length` in metres, `route.narrowest`: the smallest vessel radius on it. `route.curve`: the `THREE.CatmullRomCurve3`.
- `kit.stream(route, {{ count = 240, color, shade = 0.5, size = 0.0013, width, speed = 0.05, surgeSpeed = 0.3 }})`: blood along a route. `color` is the tint of what it runs in; the dots are drawn `shade` times as bright, so they show against it. Each dot keeps its own place across the stream, within `width` of the path, which is kept under the narrowest vessel's radius unless you give it. Returns `{{ draw(dt, {{ from = 0, to = 1, surge = 0, grow = 1 }}), reset(), dots }}`: call `draw` from `update` to move the blood on and draw it between `from` and `to`; `surge` (0 to 1) speeds it up, `grow` (0 to 1) scales the dots.
- `kit.heartbeat(t, {{ period = 1.6, systole = 0.4 }})`: `{{ squeeze, phase, contracting }}`: `squeeze` rises from 0 to 1 and back during the first `systole` share of each beat, and is 0 for the rest.
- `kit.pump(ids, squeeze, amount = 0.08)`: draws structures smaller by up to `amount` as `squeeze` goes from 0 to 1.
- `kit.seeThrough({{ walls = 0.12, path, pathOpacity = 0.3, tint }})`: the usual set-up look: every structure at `walls`, the structures in `path` a little stronger and tinted `tint`.
- `kit.steps([...], {{ showOpacity = 0.4 }})`: one entry for each step, in order; it throws unless there are exactly as many as the part has steps. An entry may have `show` (brought out to `showOpacity` and labelled), `label`, `note` (`[text, where]` or a list of them; `where` a structure id, a point or a `THREE.Vector3`), `camera` (ids, or `{{ look, side }}`), `span` (`[from, to]`), `enter(step)` (anything else the step needs, called last), and anything of your own. Returns `{{ enter, current() }}`: return its `enter` as yours, and read the showing step's entry with `current()` in `update`.
- `kit.ramp(time, over = 0.5)`: 0 to 1 over `over` seconds, such as `kit.ramp(lumen.stepTime)`; `kit.ease(x)`: an S-curve from 0 to 1.

"""

# The skill the guide with skills shows, as it would be handed in under `new_skills`, and code that calls it.
# Both are run through the checks and the trial in the tests (backend/tests/test_skills.py).
SKILL_EXAMPLE = {
    "name": "beatChambers",
    "description": "Makes chambers beat: each squeezes by `amount` for the first two fifths of every `period` seconds, then rests. `chambers` is one id or a list. Returns { update(t) }.",
    "inputs": "(chambers, { period = 1.6, amount = 0.08 })",
    "code": """\
function (chambers, options = {}) {
  const period = options.period ?? 1.6;
  const amount = options.amount ?? 0.08;
  return {
    update(t) {
      const phase = (t % period) / period;
      const squeeze = phase < 0.4 ? Math.sin((phase / 0.4) * Math.PI) : 0;
      lumen.scale(chambers, 1 - amount * squeeze);
    },
  };
}""",
    "examples": ['["left_ventricle"]', '["right_atrium", "right_ventricle"], { period: 1.2, amount: 0.05 }'],
}
SKILL_EXAMPLE_USE = """\
const beat = skills.beatChambers(["left_atrium", "left_ventricle"]);
return {
  enter(step) {
    lumen.label(step === 0 ? "left_atrium" : "left_ventricle");
  },
  update(t, dt) {
    beat.update(t, dt);
  },
};
"""

SKILLS_SECTION = (
    """## `skills`

Functions you wrote for earlier animations and kept, to call instead of writing the same thing again. The ones there are now are listed at the end of this guide, each as `skills.name(inputs)` with what it does and returns. That line is all you are told; `read_skill` shows a skill's code when you need to know more. An error thrown inside a skill names it.

Before you write a stage, look for a skill that does it, and call it. What no skill does, write with `lumen`.

### Saving a skill

What you write here that another animation could use, write as a skill: hand it in under `new_skills`, and have this animation's code call it as `skills.<name>(...)`. A skill is one move with inputs: blood flowing through whichever structures it is given, chambers beating, walls fading to show what is inside them. A whole animation is not a skill, and neither is something only this one would need.

These are checked:

- Inputs are structures. No structure, group or centre-line piece id is written inside a skill: whatever is particular to this animation comes in as an input.
- No words. A skill writes no caption of its own and states no fact. Captions come in as inputs, and the statements stay in the steps.
- `code` is one function expression, such as `function (stops, options = {}) { ... }`. It sees `lumen`, `THREE` and `skills`, and nothing of the animation's own.
- The animation's code calls it: a skill is kept only from an animation that used it and ran.
- `examples` gives __MIN_EXAMPLES__ or __MAX_EXAMPLES__ argument lists, as JavaScript, on structures other than this animation's. Each is run on its own for a few seconds. A skill that fails on one is sent back once, and left out if it fails again.

So that several can run in one animation, a skill that draws over time returns `{ enter(step), update(t, dt) }` (either may be left out), and the animation's own `enter` and `update` call them. A skill that only works something out, such as a path, returns that. Make what `update` needs once, when the skill is called, not on every frame.

`description` is one or two sentences, at most __MAX_DESCRIPTION_CHARS__ characters: what it does, what each input is and what it returns. A longer one is sent back. Hand in at most __MAX_NEW_SKILLS__ new skills at once, each under __MAX_SKILL_CHARS__ characters, and none that does what a skill you already have does.

A skill as it is handed in, with `name` "__NAME__", `inputs` "__INPUTS__" and `examples` __EXAMPLES__:

```js
__CODE__
```

and an animation's code that calls it:

```js
__USE__```

"""
    .replace("__MIN_EXAMPLES__", str(MIN_EXAMPLES))
    .replace("__MAX_EXAMPLES__", str(MAX_EXAMPLES))
    .replace("__MAX_NEW_SKILLS__", str(MAX_NEW_SKILLS))
    .replace("__MAX_DESCRIPTION_CHARS__", str(MAX_DESCRIPTION_CHARS))
    .replace("__MAX_SKILL_CHARS__", f"{MAX_SKILL_CHARS:,}")
    .replace("__NAME__", SKILL_EXAMPLE["name"])
    .replace("__INPUTS__", SKILL_EXAMPLE["inputs"])
    .replace("__EXAMPLES__", " and ".join(f"`{example}`" for example in SKILL_EXAMPLE["examples"]))
    .replace("__CODE__", SKILL_EXAMPLE["code"])
    .replace("__USE__", SKILL_EXAMPLE_USE)
)

# What differs between the guides, by placeholder.
_KIT = {
    "given": "`kit` and `lumen`",
    "names": "`kit`, `lumen`, `THREE`",
    "made": "routes, streams, vectors and lists",
    "size": ", and with `kit` well under 4,000",
    "kit_section": KIT_SECTION,
    "ends": "A centre line's points may run with the blood or against it: `kit.route` turns them for you, but with `lumen.centerline` work out which end is which from something you know, such as which end is nearer a structure's middle.",
    "seen": "- Blood inside a structure shows only through a see-through wall. Keep whatever the blood runs in at an opacity of 0.4 or less in every step (`kit.seeThrough` and `kit.steps` do), and bring a structure out with its tint, its label and the camera, not by making it solid.\n- Dots in single file read as a thin line, and dots the colour of what they run in disappear. `kit.stream` handles both; if you draw dots with `lumen.dots` yourself, give each its own offset across the stream, smaller than the narrowest vessel's radius, and make them clearly darker than the tint around them. A stream through a chamber takes a few hundred dots.\n",
    "example": EXAMPLE,
}
_RAW = {
    "given": "`lumen`",
    "names": "`lumen`, `THREE`",
    "made": "curves, vectors and lists",
    "size": " and well under 8,000",
    "kit_section": "",
    "ends": "A centre line's points may run with the blood or against it. Work out which end is which from something you know, as the example does by comparing its ends with a nearby structure's middle.",
    "seen": '- Blood inside a structure shows only through a see-through wall. Keep whatever the blood runs in at an opacity of 0.4 or less in every step, and bring a structure out with its tint, its label and the camera, not by making it solid.\n- Dots in single file read as a thin line. Give the stream width, as the example does: each dot keeps its own offset from the path, smaller than the radius of the narrowest vessel it passes through. A stream through a chamber takes a few hundred dots.\n- Dots the colour of what they run in disappear. Make them clearly darker than its tint.\n',
    "example": RAW_EXAMPLE,
}


# With skills, the agent starts from `lumen` alone and builds what `kit` gives ready-made.
_SKILLS = {
    **_RAW,
    "given": "`skills` and `lumen`",
    "names": "`skills`, `lumen`, `THREE`",
    "size": ", and with skills to call well under 6,000",
    "kit_section": SKILLS_SECTION,
}


def guide(kit: bool = True, skills: bool = False) -> str:
    """The guide the agent is given with an animation to write: with `kit`, with `lumen` alone, or with `lumen` and its own skills.

    With `skills`, the list of the skills there are now is added after it (`app.skills.listing`), since it changes from one animation to the next.
    """
    parts = _SKILLS if skills else _KIT if kit else _RAW
    given, names, made, size, kit_section, ends, seen, example = (parts[key] for key in ("given", "names", "made", "size", "kit_section", "ends", "seen", "example"))
    return f"""# Writing a code animation

A code_animation is JavaScript that you write and the student's browser runs on the model. The student walks through it step by step, reading each step's statements while the model shows that stage, and can go back or jump to any step.

## The steps

`steps` lists {MIN_STEPS} to {MAX_STEPS} steps, one for each stage of what you show. Each has a `title` of at most {MAX_STEP_TITLE_CHARS} characters, 1 to {MAX_STEP_STATEMENTS} `statements` and `seconds` ({MIN_STEP_SECONDS:g} to {MAX_STEP_SECONDS:g}): how long it shows before the next when the animation plays on its own, long enough to read its statements. Use as many steps as the process has stages, no more. The part's own `statements` are an introduction of one or two and may be empty.

The statements carry the facts, each with its source like any other statement; the notes on writing apply to them. What the animation draws is not checked against any source, so don't let it claim what you can't back: inside a chamber, a path of blood is a sketch.

## The code

`code` is the body of a function. It is given {given} (below) and `THREE` (the Three.js library). It runs once to set the animation up and returns `{{ enter(step) {{ ... }}, update(t, dt) {{ ... }} }}`.

- What the code does before it returns is the look every step starts from.
- Each time a step begins, forwards, backwards or by a jump, the model is put back to that look, every dot is hidden, and `enter(step)` is called with the step's number, counted from 0. So `enter` only adds what its own step needs: what is named, captioned and brought out, and where the camera looks. Step `i` of the code is `steps[i]` of the hand-in, so the code must handle exactly as many steps as you list.
- `update(t, dt)` is called on every frame, with the seconds since the animation started and since the last frame. Read `lumen.step` and `lumen.stepTime` in it to draw the step that is showing. Variables of your own carry on from step to step: reset them in `enter` if a step needs that.
- Everything is in the model's own frame, in metres: x toward the patient's left, y up, z toward the front. The heart is about 0.12 m tall. A particle of blood is a dot about 0.0012 m in radius.
- Only {names} and plain JavaScript are there. There is no window, document, fetch, import, require, eval, timer or clock: keep time with `t`, `dt` and `lumen.stepTime`.
- `update` runs sixty times a second. Make {made} once, in the set-up, and reuse them.
- Keep the code under {MAX_AGENT_CODE_CHARS:,} characters. Comment what each stretch of it is for.
- Your reply has to hold the code, every statement and your own reasoning, and a reply that runs out of room is lost whole. So settle what each step shows, then write the code once, in the hand-in: don't write it out beforehand. Most processes need six steps or fewer{size} characters of code.

{kit_section}## `lumen`

`ids` is one id or a list of ids, and may include group ids, which stand for every structure in the group. A point is `[x, y, z]`. A wrong id or a value that is not a number throws an error that names it.

- `lumen.structures`: the id of every structure on the model.
- `lumen.steps`, `lumen.step`, `lumen.stepTime`: how many steps the part has; the one showing, from 0; the seconds since it began.
- `lumen.colors`: `oxygenRich`, `oxygenPoor`, `highlight`, `compare`, `damage`, `lost`: the colors the rest of the app uses, as numbers.
- `lumen.center(id)`: the middle of a structure, a point that is inside it: the middle of a chamber's cavity, a point halfway along a long vessel's trunk.
- `lumen.bounds(id)`: its box, `{{ min, max, center, size }}`, each a point. `center` is the same point as `lumen.center(id)`, which need not be the middle of the box.
- `lumen.pieces(id)`: a vessel's centre-line pieces as `[{{ id, length }}]`, the trunk first and then its branches. Empty for a structure that is not a tube.
- `lumen.centerline(pieceOrStructureId)`: the points along one piece. A structure id stands for its first piece. Throws for a structure with no centre line.
- `lumen.pointAt(pieceId, metres)`: the point that far along a piece.
- `lumen.tint(ids, color)`: tint structures; `null` takes the tint off.
- `lumen.opacity(ids, value)`: 1 is solid, 0 hides, between is see-through.
- `lumen.scale(ids, factor)`: draw structures bigger or smaller around their own middles, 0.2 to 3; 1 is their own size. A chamber squeezing is a scale a little under 1.
- `lumen.label(ids, shown = true)`: show structures' name labels, or stop.
- `lumen.note(text, where)`: pin a caption of at most 32 characters to a structure id or a point; the same text again moves it and `null` removes it. At most 6 at once. A caption names a place or a direction ("to the lungs"); facts go in statements.
- `lumen.camera(ids, side = null)`: glide the camera to frame structures, from `"anterior"`, `"posterior"`, `"left"`, `"right"`, `"superior"` or `"inferior"`, or with `null` from the side they show best from.
- `lumen.dots(count, {{ color, size }})`: small spheres to place on each frame, such as particles of blood; `size` is a radius in metres. Returns `{{ place(i, point, size), color(i, color), hide(i) }}`. A dot shows once it is placed. At most 4000 dots in all.
- `lumen.group`: a `THREE.Group` in the model's frame for anything else you want to draw. It is removed when the part ends, but not reset between steps: that is yours to do.

## What the model gives you

In the structure list, a `tube` is a vessel with a centre line; a `surface` (a chamber, a valve leaflet, a muscle) has none, so use its `center` and `bounds`. {ends} `describe` tells you a vessel's pieces and lengths before you write.

To hide what is in front of the action, fade it with `lumen.opacity` in the code: a faded wall still gives the student their bearings, which a hidden one does not. Leave the part's `hide` empty unless something must be gone for the whole part.

## So that it can be seen

Nobody looks at the animation before the student does, and the run below can't tell whether it reads. This is what was wrong with an animation that ran without an error:

{seen}- A note that repeats a label ("left atrium" next to the label Left atrium) adds nothing: use notes for what no label says, such as a direction or a valve opening. Two notes closer than about 0.02 m cover each other.

## Before the student sees it

When you hand the part in, the code is run through every one of its steps, and then the steps are visited out of order. You are told what went wrong: an error with its message, a structure that is not on the model, steps that all look alike, dots drawn far from the model. Fix what it says and hand the whole part in again.

## An example that works

A part with {EXAMPLE_STEPS} steps. Write your own for what you were asked to show; don't reuse this one's subject.

```js
{example}```"""


GUIDE = guide(kit=True)
RAW_GUIDE = guide(kit=False)
SKILLS_GUIDE = guide(skills=True)

assert MAX_AGENT_CODE_CHARS <= MAX_CODE_CHARS
