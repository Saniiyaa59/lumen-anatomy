// Try a code animation out without a browser. The backend runs this before it gives
// the student an animation the agent wrote (backend/app/trial.py).
//
//   node scripts/try-animation.mjs < input.json        (from frontend/)
//
// The input is { code, steps, seconds, bounds }, as src/session/trial.ts describes. The
// last line printed is RESULT followed by { "problems": [...], "steps": [...] }: an empty
// list of problems means the code ran through every step, and `steps` says what each one
// showed. The code under trial may print lines of its own before it.
//
// The trial is the browser's own runner, loaded through Vite so that its TypeScript and
// the model's JSON files are read the way the app reads them.
import { fileURLToPath } from "node:url";
import { runnerImport } from "vite";

const RESULT = "LUMEN_TRIAL_RESULT ";

async function readInput() {
  const chunks = [];
  for await (const chunk of process.stdin) chunks.push(chunk);
  return JSON.parse(Buffer.concat(chunks).toString("utf-8"));
}

const input = await readInput();
const root = fileURLToPath(new URL("..", import.meta.url));
const { module } = await runnerImport(fileURLToPath(new URL("../src/session/trial.ts", import.meta.url)), { root, logLevel: "silent" });
// Exit only once the line has been written: stdout to a pipe is asynchronous on macOS, so
// exiting straight after console.log cuts off anything past the pipe's 64 KB buffer. Vite may
// leave watchers open, so the exit itself is still needed.
process.stdout.write(RESULT + JSON.stringify(module.runTrial(input)) + "\n", () => process.exit(0));
