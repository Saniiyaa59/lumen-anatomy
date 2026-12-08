# Frontend manual test checklist

Run through the section for each finished phase before merging.

## Phase 0 — setup

- [ ] `npm run dev` starts on http://localhost:5173 without errors
- [ ] Drag rotates the camera; scroll zooms; right-drag pans
- [ ] Resizing the window keeps the model undistorted
- [ ] With the backend running, the top bar shows a green dot and "Backend: connected"
- [ ] With the backend stopped, it shows a red dot and "Backend: unreachable" after reload
- [ ] In a narrow window only the dot is shown while connected; pointing at it gives the text
- [ ] `window.lumen` is defined in the browser console
- [ ] The medical-advice disclaimer is visible at the bottom

## Heart model and selection

- [ ] The heart loads in the anterior view, with red and blue vessels, and the browser console shows no warnings about missing meshes or structures
- [ ] Hovering a structure makes it slightly bigger, shows its name next to the cursor and turns the cursor into a pointer; moving off it undoes all three
- [ ] The hovered structure keeps its own color, and it grows and shrinks smoothly, not in a jump
- [ ] Hovering a thin vessel (e.g. a coronary artery) makes it visibly thicker
- [ ] Hovering a chamber doesn't hide the coronary vessels lying on it, and they can still be hovered and clicked
- [ ] No hover feedback appears while dragging to rotate
- [ ] Clicking a structure turns it gold and shows one chip with its name
- [ ] Clicking a different structure replaces the selection
- [ ] Shift-clicking adds structures; the chips are numbered in click order
- [ ] Shift-clicking a selected structure removes it
- [ ] A chip's × removes only that structure
- [ ] Esc clears the selection; so does a plain click on empty space
- [ ] Dragging to rotate never changes the selection
- [ ] Each valve leaflet is its own structure: clicking one selects that leaflet only
- [ ] After the chambers are hidden in the structures panel, the valves and papillary muscles can be hovered and clicked
- [ ] The thin coronary arteries can be clicked after zooming in
- [ ] `lumenSelection.getState()` in the console lists `selected` in click order and one `clickLog` entry per selected structure; a click in the 3D view also has `place.point`

## Your notes on a structure

- [ ] A chip's page button opens a note card for that structure with the cursor in it; Save is greyed out until something is typed, and the card then says "Not saved yet"
- [ ] Save (or Ctrl+Enter) keeps the note, closes the card and fills the chip's button in; Cancel closes the card and leaves the note as it was
- [ ] Clicking a structure that has a note only selects it: no note card comes up. After a reload the note is still there when its floating icon or its chip's page button is clicked
- [ ] With two structures selected, each chip opens its own note, one at a time
- [ ] A note with unsaved text stays on screen when another structure is clicked or the selection is cleared, Esc does not close it, and the other chips' page buttons are greyed out until it is saved or cancelled
- [ ] With nothing unsaved, Esc in the note closes the card and leaves the selection; removing the structure from the selection closes it too
- [ ] A saved note's card has Delete at its top right; pressing it asks "Delete this note?", Keep goes back, and Delete removes the note, closes the card and takes the note's marks away
- [ ] A note that was never saved has no Delete; saving an emptied note removes it too
- [ ] In the structures panel, a structure with a note has a page mark; clicking the mark selects it and shows the note
- [ ] A structure with a note has a white page icon with a purple outline floating on it in the 3D view, round with a point at its top left; the point stays on the structure as the view is rotated; saving a first note adds the icon and removing the note takes it away
- [ ] Clicking the floating icon selects the structure and shows its note, also when the structure was already selected and the card closed
- [ ] The floating icon is not drawn while its structure is hidden in the structures panel or turned away behind the heart
- [ ] Switching Notes off in the top bar takes the floating icons off the model; a chip's page button still opens a note. Switching Notes back on brings the icons back
- [ ] While a session with a plan is open no note icon floats on the model, whatever the Notes switch says; the icons are back once it is closed, and they stay while exploring with no plan
- [ ] While a case is asking for a place, or a question asks what is highlighted, the chips have no page button and no note is shown

## Recenter

- [ ] After rotating, zooming and panning (right-drag), "Recenter" (top bar) glides the camera back to the starting front view, centered, at the starting zoom
- [ ] From behind the heart, the camera swings around it rather than passing through it
- [ ] Dragging during the glide stops it and gives control back straight away
- [ ] Recenter doesn't change the selection or which structures are hidden

## Labels

- [ ] On load, each structure that can be seen has a faint name label beside the heart, joined to it by a thin line ending in a dot on the structure
- [ ] Structures that can't be seen (e.g. the valves inside the chambers) have no label
- [ ] Rotating and zooming move the labels with the heart, without stutter; labels never overlap each other
- [ ] Labels appear for structures that come into view and disappear for ones that turn away
- [ ] The "Labels" switch (top bar) hides every label and line; switching it back on shows them again
- [ ] A label that lies over the model (zoomed in, or a narrow window) can still be read
- [ ] Hovering a structure, or selecting it, makes its label and line bright
- [ ] Hovering a label makes its structure bigger, as hovering the structure does
- [ ] Clicking a label selects its structure; Shift-click adds it to the selection
- [ ] After the chambers are hidden in the structures panel, the valves and papillary muscles get labels

## Structures panel

- [ ] The Structures list (opened from "Structures" in the top bar) shows the atlas groups (Heart first), each with its structures under it and a color dot matching the 3D model; a branch is indented under the vessel it comes off
- [ ] A structure's eye button hides it in the 3D view and dims its row; clicking again shows it
- [ ] A group's eye button hides every structure listed in the group; clicking again shows them all
- [ ] With only some of a group hidden, the group's eye is dimmed and one click shows the whole group
- [ ] Hidden structures can't be hovered or clicked in the 3D view, and structures behind them can
- [ ] "Show all" brings everything back, and is greyed out when nothing is hidden
- [ ] A group's name collapses and expands its list
- [ ] × closes the list; the "Structures" button reopens it with the same items hidden
- [ ] `lumen.setVisibility({ structureIds: ['aortic_arch'] }, false)` in the console also updates the panel's eye for the aortic arch
- [ ] `lumen.setVisibility({ groups: ['cardiac_veins'] }, false)` hides every cardiac vein

## Layout

- [ ] Light theme throughout: a pale background, white panels, dark text; nothing is left dark
- [ ] The 3D view fills the page left of the session panel, with a top bar over its top-left corner (Lumen, Recenter, Labels, Structures, backend status) and the session in a rounded white panel on the right
- [ ] With no session open, the panel asks "What do you need to be ready for?", with a suggestion and an input box at the bottom
- [ ] "Lumen" in the top bar opens a menu with "New session" and History; choosing something, Esc, or a click anywhere else closes it
- [ ] "Structures" in the top bar opens a compact list over the model and closes it again; its × also closes it. Opening it closes the Lumen menu, and the other way round
- [ ] During a session, dots at the bottom left show one per part with the current one ringed, and "Part 2 of 5"; a dot for a part already seen goes back to it; on the summary it reads "Summary"
- [ ] Outside a session there are no dots
- [ ] Dragging the border between the 3D view and the session panel resizes both; the model redraws as you drag and is never squashed
- [ ] Pointing at the border shows a short bar that grows and turns violet
- [ ] The session panel stops at about 340 px narrow and at 60% of the window wide
- [ ] Double-clicking the border returns it to the default width; with the border focused, the left and right arrow keys move it
- [ ] The width survives a reload
- [ ] After the border is dragged during a session part, the camera re-aims so the part's artery is still in view

## History

History is in the menu under "Lumen" in the top bar.

- [ ] Starting a session adds it to History with its request and the time
- [ ] "New session" returns to the start screen and resets the heart; the session stays in History
- [ ] Clicking a History entry reopens it on the part where it was left, with the slider position and case answers as they were
- [ ] After a reload the History is still listed and its entries still reopen
- [ ] Hovering an entry shows a ×, which removes it; removing the open session closes it

## Sessions through the backend

Run with the backend started.

- [ ] Typing a request and pressing Enter starts a session: what you typed appears as the message and as the title, and the line under the title ends "from the backend"
- [ ] The box is one line tall, grows to two and then three lines as the text wraps, scrolls after that, and shrinks again when text is deleted; the attach and send buttons stay on the last line; Shift+Enter starts a new line
- [ ] The paperclip opens a file picker for PDFs; the chosen file's name appears above the input with a × to remove it
- [ ] "Next" briefly reads "Loading…" while a part is fetched, then the part opens; going Back and Next again does not fetch a part twice
- [ ] After answering the case, `GET /api/sessions/{id}` (see the API docs page) lists each click with its attempt number and whether it was correct, and the notes' file name
- [ ] "See the summary" fetches the summary; the backend then reports the session as finished
- [ ] With the backend stopped, starting a session shows "The session couldn't start" with the reason and "Play the built-in sample instead", which plays the same session marked "built-in sample"
- [ ] Stopping the backend mid-session, then pressing Next, shows the reason and turns the button into "Try again"; the parts already received stay usable
- [ ] On the start screen and in a session from the backend, with structures selected, the message box says "Asking about:" and their names in click order; with nothing selected the line is not there
- [ ] A session asked for with structures selected shows "Asked about:" and their names under the request's bubble, also while the tutor asks its question before planning; the selection itself is cleared when the session starts
- [ ] A message sent with structures selected keeps "Asked about:" and their names under its bubble, also after the selection changes; one sent with nothing selected has nothing under it
- [ ] Reopening a backend session from History after the backend restarted shows what was already received, and Next carries on from where it was left

## Sessions built by the agent

These spend API credit. Set `SESSION_SOURCE=agent` and a key in `.env`, restart the backend, and set it back to `sample` afterwards.

- [ ] The start screen says sessions are built by Claude and take about a minute
- [ ] Starting a session shows "The tutor is reading and planning", then a plan of three or four parts ending in a case
- [ ] A vague request ("help me with my exam tomorrow", no notes) gets a question with three answers as buttons and "Other" last; picking an answer plans the session
- [ ] "Other" opens a box under the buttons with the cursor in it; typing an answer and pressing Enter or Send plans the session from it; Escape closes the box
- [ ] "What the model can and can't show" lists things specific to the request
- [ ] Each part opens with what it is about in view; nothing it talks about is hidden behind another structure
- [ ] Every statement has a source; opening an atlas link shows an article that says what the statement says
- [ ] Each statement ends with its source as a pill on the same line (wrapping to the next only when it doesn't fit). A statement the tutor wrote from its own knowledge ends with an amber pill with an exclamation mark, "Unverified", and none of those gives a length in mm or cm
- [ ] With notes attached, some statements read "Your notes: <file>, page N", and that page says so
- [ ] A case's story does not name the answer, and only one place fits it
- [ ] Answering a case wrongly once, then pressing Next, sometimes adds a part to the plan that addresses the mistake
- [ ] The summary's "worth another look" reflects what was actually answered wrongly
- [ ] `GET /api/sessions/{id}` shows `source: agent`, the number of requests to Claude, the tokens used, and any parts given up on

### An animation written by the agent

Ask for a process, such as "Show me how blood gets through the right side of the heart". An animation takes a few minutes to build.

- [ ] The plan has one part headed "Generated animation" and no more than one
- [ ] While it is built, the waiting line says "Trying the animation out, step by step" at some point
- [ ] It opens with step 1 playing: something moves on the model, and the title and statements under the controls are that step's
- [ ] Every step looks different on the model (what is named, captioned or brought out, and where the blood is), and matches what its statements say
- [ ] Going back a step, and jumping with the dots, shows each step as it was the first time, with nothing left over from another step
- [ ] Blood stays inside the vessels and chambers it is said to run through, and runs the right way
- [ ] The backend's terminal shows each hand-in of the part: "submit_code_animation accepted", or "rejected: part.code: ..." with what the trial found, followed by another try
- [ ] If the animation stops in the browser, the card says "The tutor is rewriting it" with every step's reading under it, and after a minute or so the animation plays; the terminal shows a "repair" stage

## Sample session

- [ ] Starting a session (by the suggestion or by typing) shows the request as a message, then a Plan card, then part 1 as an open card
- [ ] Part 1 looks down on the heart with the great vessels hidden. The right coronary artery keeps its own red, and every other structure is washed out and see-through; clicking a washed-out structure brings it back solid, in the selection's yellow
- [ ] In part 1 the names "Left coronary artery" and "Right coronary artery" are purple pills with purple leader lines, and the other names stay plain. The left one is named even though it sits behind washed-out structures
- [ ] Outside a session, the aortic arch and the left coronary artery can be hovered and clicked like any other structure (they share a triangle list in the model file with the right pulmonary artery)
- [ ] Every statement has a source under it; atlas sources are links that open the article
- [ ] "Next" and "Back" move between parts; earlier parts stay in the thread as one-line cards, and clicking one reopens it
- [ ] The input box is greyed out during a session and says asking mid-session isn't built yet
- [ ] Part 2: the left coronary artery and its branches keep their own red and their names are purple pills, and every other structure is washed out and see-through, as in part 1. A pale pink pulse (not cyan) runs from the top of the heart down both the anterior interventricular and the circumflex artery, pauses, and repeats
- [ ] Part 5: the anterior interventricular artery keeps its own red and every other structure is washed out and see-through, as in parts 1 and 2. Dragging the slider moves an amber mark along the artery and turns everything beyond it dark grey, branches included, which still stands apart from the pale washed-out heart; clicking the artery moves the mark there
- [ ] Part 5: the boxed text under the slider changes when the mark crosses 47 mm
- [ ] Part 6: labels and the hover name disappear while the case is waiting for a click
- [ ] Part 6: clicking far down the artery gives "Not quite" with a reason, marks the click in red, and offers "Show me the answer"; the click does not select anything
- [ ] Part 6: clicking the artery near its start gives "Correct", paints the right stretch green, and the labels come back
- [ ] Part 6: "Show me the answer" paints the right stretch green without counting as correct
- [ ] The summary lists the case as "correct on try N" (or "answer shown"), then what was solid, what to look at again, and the sources
- [ ] Whatever a part hides shows as a crossed-out eye in the Structures panel, and clicking that eye brings the structure back
- [ ] Reaching the summary resets the heart: everything is shown, nothing is painted or tinted, and the camera glides back to the starting front view
- [ ] "Finish" or "New session" returns to the start screen and leaves the heart reset in the same way, whichever part was open
- [ ] During parts 1 to 5, clicking a structure still selects it as usual

## Code animation

Part 4 of the sample session, from the backend or built in.

- [ ] The part after the scene is headed "Generated animation": the heart turns see-through and the right side is tinted blue. Under the introduction are ‹, Pause, › and six dots, then "1 Two great veins bring the blood back" with its two statements
- [ ] Step 1, seen from the right: dark blue dots run down the superior vena cava and up the inferior vena cava and stop at the right atrium. Both veins are named, with the captions "from the upper body" and "from the lower body"
- [ ] Left alone it moves on by itself, about every ten seconds: 2 the atrium (dots reach the tricuspid valve), 3 "tricuspid valve" captioned (dots from the atrium into the ventricle), 4 "pulmonary valve" captioned (dots through the ventricle), 5 "to the lungs" (dots up the pulmonary trunk), 6 the whole path. Each step shows its own title and statements only, and the camera moves to it
- [ ] In every step the right atrium squeezes a little, then the right ventricle, and the dots move fastest while the ventricle squeezes
- [ ] ‹ and › go back and forward one step and pause it ("Paused." in the hint); the dots keep running on that step. A dot jumps to its step. "Play" carries on from there
- [ ] On step 6 the middle button is "Replay", which goes back to step 1 and plays
- [ ] The statements marked "Unverified" have the amber pill, and the summary's sources list it spelled out: "Tutor's own knowledge, not checked against a source"
- [ ] Going to another part and coming back opens the animation on the step it was left on
- [ ] "Next" or "Back" (the part's own) puts the heart back: solid, untinted, its own size, with no dots and no captions
- [ ] The model can still be turned and zoomed while the animation plays

## Position on a vessel

- [ ] With no session open, clicking a coronary artery shows a box (bottom left) with its name, the distance from where it begins, which piece (main trunk or a branch) and the distance along that piece
- [ ] Clicking further along the same artery gives a larger distance; clicking a side branch names a branch, not the main trunk
- [ ] "Click was … from the centre line" is about the vessel's radius (under 2 mm on a coronary artery)
- [ ] Clicking a chamber shows the box with the point only and says it is not a vessel
- [ ] The box is not shown while a session is open
