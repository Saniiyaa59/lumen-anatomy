# Deploying Lumen

Lumen runs as one container on [Railway](https://railway.com): the backend, which also serves the built frontend, and a volume for its database. `Dockerfile`, `.dockerignore` and `railway.json` are all it needs from the repo.

Run exactly one instance. Sessions being built live in the process's memory, so a second copy, or a second uvicorn worker, would not find them.

## First deploy

1. In the [Anthropic console](https://console.anthropic.com), make a key for this deployment only and set a monthly spending limit on it. That limit is the one that holds whatever goes wrong in the app.
2. Push the branch to GitHub. In Railway: **New Project → Deploy from GitHub repo**, and pick the repo and branch. Railway finds the Dockerfile by itself.
3. Add a **volume** to the service, mounted at `/app/data`. Without one, every deploy empties the database.
4. Set the service's **variables**:

   | Variable | Value |
   | --- | --- |
   | `ACCESS_PASSWORD` | A long one, such as four random words. Shared by everyone you let in. |
   | `DAILY_BUDGET_USD` | `5`, say. A five-part session costs about $1. |
   | `SESSION_SOURCE` | `sample` for the first deploy, then `agent` |
   | `ANTHROPIC_API_KEY` | The key from step 1; needed for `agent` |

   `PORT` is set by Railway. The other settings in `.env.example` work here too. `FRONTEND_ORIGIN` and `VITE_API_BASE` are not needed: the page and the API share an address.
5. Under **Settings → Networking**, generate a domain. Open it, sign in, and play the sample session, which is free.
6. Change `SESSION_SOURCE` to `agent` and run one real session.

With `SESSION_SOURCE=agent` and no `ACCESS_PASSWORD`, the container refuses to start.

## What protects it

- **The password** covers everything but `/api/health`. Changing it signs everyone out. It is one shared password, not accounts: it doesn't tell visitors apart.
- **The daily budget** is counted from the tokens of every request (`backend/app/access.py`), at the default model's prices, and starts again at midnight UTC. Once it is reached no new session starts; sessions under way may go on to 1.5 times it. Requests already in flight still finish, so the day can end slightly over.
- **The animation trial** runs code Claude wrote, in Node on the server (`backend/app/trial.py`). That process gets none of the backend's environment variables, can read only the frontend and the assets, can't write files or start programs, and doesn't run as root. It can still reach the network.

## Good to know

- Allow about 1 GB of memory: the backend reaches about 0.5 GB while it works out what views show, and an animation's trial takes about 0.2 GB more. A container that runs out is killed, and the page says "The backend refused the request (502)" with no reason.
- Railway closes a request after 5 minutes with no data. Animations can take that long, so the browser waits for parts in turns of 20 seconds.
- A deploy restarts the app. Saved sessions survive; parts being built at that moment are built again, which costs a little.
- To check the image on your own machine (Docker needed):

  ```bash
  docker build -t lumen . && docker run --rm -p 8000:8000 -e ACCESS_PASSWORD=test lumen
  ```

## Adding the microphone and natural voice

They are left out of the image, since they take most of the memory. The microphone button isn't shown, and the speaker button reads with the browser's own voice. To add them, set the variable `SPEECH=true` and redeploy. Allow about 2 GB of memory; the first use downloads about 850 MB to the volume.
