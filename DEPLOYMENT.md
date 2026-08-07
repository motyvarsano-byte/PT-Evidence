# Deploying PT Evidence to GitHub + Render (Free Plan)

A complete, beginner-friendly guide. If you have **never deployed a web app
before**, follow this top to bottom — every command and every button is spelled
out. Total time: about **15–20 minutes**.

At the end there is a **"10 Simple Steps" quick reference**.

---

## What you are about to do

PT Evidence is a Python web app (FastAPI). "Deploying" means putting the code on
the internet so it has its own web address (URL) that anyone with the link can
open. We do this in two stages:

1. **GitHub** — an online home for your code.
2. **Render** — a hosting service that takes the code from GitHub, installs it,
   and runs it on a public URL. We use Render's **Free** plan.

### Things to know about the Free plan (normal, not bugs)

- **It sleeps.** After ~15 minutes with no visitors, the app goes to sleep. The
  next visit "wakes" it, which takes **~30–60 seconds** (the page may hang, then
  load). This is expected on the free plan.
- **Storage is temporary.** The app keeps a small local database (`data/pt_evidence.db`)
  as a *cache* of PubMed results. On the free plan this cache is wiped on every
  redeploy/restart. That's fine — the app simply refetches from PubMed the first
  time you load the feed (which can take up to a minute). No data is lost because
  PubMed is the real source.

---

## Before you start — a 3-item checklist

1. **Git installed?** Open a terminal (on Windows: **Git Bash** or **PowerShell**)
   and run:
   ```
   git --version
   ```
   If you see a version number, you're good. If not, install it from
   https://git-scm.com/downloads and reopen the terminal.

2. **A GitHub account** — free, at https://github.com/signup

3. **A Gemini API key** (enables the AI summaries) — free, at
   https://aistudio.google.com/apikey → **"Get API key"** → copy the long string
   it gives you. Keep it somewhere safe for a few minutes. You can also deploy
   *without* a key and add it later — the app runs either way.

> The project has already been prepared for deployment for you: the start/build
> settings live in `render.yaml`, secrets are read from environment variables,
> and no secret is stored in the code.

---

## Step 1 — Create a GitHub repository

1. Go to https://github.com/new
2. **Repository name:** `pt-evidence`
3. **Description** (optional): `Private clinical research evidence app`
4. Choose **Private** (recommended — this is your personal tool) or Public.
5. **Do NOT** check "Add a README", "Add .gitignore", or "Add a license".
   The project already has these; adding them here causes conflicts.
6. Click **Create repository**.
7. Leave that page open — GitHub shows you a URL like
   `https://github.com/YOUR-USERNAME/pt-evidence.git`. You'll need it next.

---

## Step 2 — Upload the project to GitHub

The project folder is **already a Git repository**, so you don't need `git init`.
Open your terminal **inside the project folder**:

```
cd "C:/Users/motyv/OneDrive/Desktop/Claude Practice/Projects/pt-evidence"
```

Then run these commands one at a time (replace `YOUR-USERNAME` with your real
GitHub username):

```bash
# 1. Rename the current branch to "main" (GitHub's default, and what render.yaml expects)
git branch -M main

# 2. Stage all files and commit them
git add -A
git commit -m "Prepare PT Evidence for deployment"

# 3. Connect your local repo to the GitHub repo you just created
git remote add origin https://github.com/YOUR-USERNAME/pt-evidence.git

# 4. Upload (push) your code to GitHub
git push -u origin main
```

**About the sign-in prompt:** the first `git push` will ask you to log in to
GitHub. On Windows, a browser window usually opens — just sign in and approve.
(If it asks for a *password* in the terminal, that won't work anymore; use the
browser sign-in, or the **GitHub Desktop** app below.)

> **Easiest alternative for total beginners — GitHub Desktop:**
> Install https://desktop.github.com/ → **File → Add local repository** → pick the
> `pt-evidence` folder → **Publish repository**. It does Steps 1–2 with buttons.

When done, refresh your GitHub repository page — you should see all the project
files (`run.py`, `app/`, `static/`, `render.yaml`, etc.).

> ✅ You will **not** see a `.env` file or a `data/` folder on GitHub. That is
> **correct and intentional** — those are ignored so your secret key never leaves
> your computer.

---

## Step 3 — Create a Render account

1. Go to https://render.com and click **Get Started** / **Sign Up**.
2. Choose **"Sign up with GitHub"** (easiest — it links the two services in one
   step). Approve the authorization prompt.
3. If Render asks about a plan, choose the **Free / Individual** option.

---

## Step 4 — Connect GitHub to Render

If you signed up with GitHub, this is mostly done. To be sure Render can see your
new repo:

1. In the Render dashboard, when creating a service (next step), click
   **"Connect GitHub"** / **"Configure account"** if prompted.
2. GitHub will ask which repositories Render may access. Choose **"Only select
   repositories"** and pick **`pt-evidence`** (or "All repositories"), then
   **Save**.

---

## Step 5 — Create the Web Service on Render

You have two paths. **Path A (Blueprint) is the easiest** because the project
includes a `render.yaml` that fills in every setting for you.

### Path A — Blueprint (recommended)

1. In the Render dashboard click **New +** (top right) → **Blueprint**.
2. Select your **`pt-evidence`** repository → **Connect**.
3. Render reads `render.yaml` and shows a service named **pt-evidence** with the
   build/start commands already filled in.
4. It will prompt you for the value of **`GEMINI_API_KEY`** (because it's a
   secret). Paste your Gemini key here. (You may leave it blank to deploy without
   AI summaries and add it later.)
5. Click **Apply** / **Create**. Skip to **Step 7** to watch it deploy.

### Path B — Manual (if you prefer, or if Blueprint isn't shown)

1. Click **New +** → **Web Service**.
2. Select your **`pt-evidence`** repository → **Connect**.
3. Fill in these fields **exactly**:

   | Field | Value |
   |---|---|
   | **Name** | `pt-evidence` (becomes part of your URL) |
   | **Language** / Runtime | **Python 3** |
   | **Branch** | `main` |
   | **Region** | Pick the one closest to you (e.g. **Frankfurt** for Europe/Israel) |
   | **Root Directory** | *(leave blank)* |
   | **Build Command** | `pip install -r requirements.txt` |
   | **Start Command** | `uvicorn run:app --host 0.0.0.0 --port $PORT` |
   | **Instance Type** | **Free** |

4. Add environment variables — see **Step 6** below (do this *before* clicking
   Create, using the "Advanced" / "Environment Variables" section, or add them
   right after in the **Environment** tab).
5. Click **Create Web Service**.

> ⚠️ The **Start Command must be exactly** `uvicorn run:app --host 0.0.0.0 --port $PORT`.
> - `--host 0.0.0.0` lets Render reach the app (using `127.0.0.1` would make it
>   unreachable and the deploy will fail its health check).
> - `--port $PORT` uses the port Render assigns. Do **not** hardcode a number.

---

## Step 6 — Environment Variables (including GEMINI_API_KEY)

Environment variables are how secrets and settings reach the app **without**
putting them in the code. Set these in Render:

| Key | Value | Required? |
|---|---|---|
| `GEMINI_API_KEY` | *your key from aistudio.google.com/apikey* | Needed for AI summaries |
| `PYTHON_VERSION` | `3.12.10` | Set automatically by `render.yaml` |
| `PT_EVIDENCE_MODEL` | `gemini-3.5-flash-lite` | Optional (default) |

**To add/edit them manually:** open your service → **Environment** tab (left
sidebar) → **Add Environment Variable** → type the **Key** and **Value** →
**Save Changes**. Saving triggers a new deploy automatically.

- With **Path A (Blueprint)**, `PYTHON_VERSION` and `PT_EVIDENCE_MODEL` are
  already set for you; you only supply `GEMINI_API_KEY`.
- **Never** paste your key anywhere in the code or in a file you push to GitHub.
  Environment variables are the safe place for it.

---

## Step 7 — Deploy and verify it worked

1. Render starts building immediately. Open the **Logs** tab and watch. A
   successful deploy ends with lines similar to:
   ```
   ==> Running 'uvicorn run:app --host 0.0.0.0 --port 10000'
   ==> Your service is live 🎉
   ```
2. At the top of the page you'll see your public URL, like
   `https://pt-evidence.onrender.com`. Click it.
3. **Verify the app itself:**
   - The PT Evidence interface should load.
   - Add `/api/status` to the URL, i.e. open
     `https://pt-evidence.onrender.com/api/status`. You should see something like:
     ```json
     {"ai":"ready","model":"gemini-3.5-flash-lite", ...}
     ```
     - `"ai":"ready"` → your Gemini key is working. 🎉
     - `"ai":"no_api_key"` → the app works, but you haven't set a valid
       `GEMINI_API_KEY` yet (revisit Step 6). AI summaries will show a "key
       missing" notice until you do.
   - In the app, load the **feed** or run a **search**. The very first load can
     take up to a minute while it fetches from PubMed — this is normal.

> The first request after the app has been idle for a while will be slow
> (~30–60s) because the free plan puts it to sleep. Wait it out; it will load.

---

## Step 8 — Update the website after future code changes

Every time you change the code and want the live site updated, just push to
GitHub. Render auto-deploys the new version (this is `autoDeploy: true` in
`render.yaml`).

From the project folder:

```bash
git add -A
git commit -m "Describe what you changed"
git push
```

Within a minute or two Render notices the new commit, rebuilds, and swaps in the
new version automatically. Watch progress in the **Logs** / **Events** tab.

To roll back a bad change: Render dashboard → your service → **Events** (or
**Deploys**) → find a previous successful deploy → **Rollback**.

---

## Step 9 — Common deployment mistakes and how to fix them

| Symptom | Cause | Fix |
|---|---|---|
| Deploy fails, logs say **"No open ports detected"** or health check fails | Start command used `127.0.0.1` or a hardcoded port | Set Start Command to exactly `uvicorn run:app --host 0.0.0.0 --port $PORT` |
| Logs say **`ModuleNotFoundError`** (e.g. `fastapi`, `uvicorn`) | Dependencies weren't installed | Confirm Build Command is `pip install -r requirements.txt` and that `requirements.txt` is in the repo |
| Logs say **`Error loading ASGI app. Could not import module "run"`** | Wrong start command or wrong Root Directory | Root Directory must be blank (repo root, where `run.py` lives); module path is `run:app` |
| Build fails mentioning the **Python version** (e.g. `3.12.10` not available) | That exact patch isn't offered by Render | Change `PYTHON_VERSION` to a nearby version like `3.12.8` or `3.11.9` (Environment tab), or edit `.python-version`, then redeploy |
| App loads but AI summaries say **"key missing"**; `/api/status` shows `"ai":"no_api_key"` | `GEMINI_API_KEY` missing or misspelled | Re-add it in the **Environment** tab, spelled exactly `GEMINI_API_KEY`, no quotes, no spaces; Save |
| App loads but AI summaries error (`/api/status` shows `ready` but summaries fail) | Invalid/expired key, or the model name isn't available to your key | Generate a fresh key at aistudio.google.com/apikey; if needed set `PT_EVIDENCE_MODEL` to a model your key can use |
| First page load is very slow or times out once | Free-plan sleep, or first-ever PubMed fetch | Normal — wait 30–60s and reload |
| `git push` rejected: **"failed to push some refs"** | The GitHub repo already had commits (e.g. you added a README on GitHub) | Run `git pull --rebase origin main` then `git push` again |
| Terminal keeps asking for a **password** on push and rejects it | GitHub no longer accepts account passwords over HTTPS | Use the browser sign-in popup, a Personal Access Token, or **GitHub Desktop** |
| Your **API key** accidentally ended up on GitHub | A secret was committed | Immediately **revoke** the key at aistudio.google.com/apikey, generate a new one, and set it only as an environment variable |

---

## 10 Simple Steps (quick reference)

1. **Get a Gemini API key** at https://aistudio.google.com/apikey and copy it.
2. **Create a new GitHub repo** named `pt-evidence` (Private, no README/gitignore/license).
3. In the project folder, run: `git branch -M main`
4. Run: `git add -A && git commit -m "Prepare for deployment"`
5. Run: `git remote add origin https://github.com/YOUR-USERNAME/pt-evidence.git`
6. Run: `git push -u origin main` (sign in to GitHub when prompted).
7. **Sign up at Render** (https://render.com) using **"Sign up with GitHub"**.
8. Click **New + → Blueprint**, pick the `pt-evidence` repo, and **paste your
   `GEMINI_API_KEY`** when asked, then **Apply**.
   *(Manual alternative: New + → Web Service; Build =* `pip install -r requirements.txt`*,
   Start =* `uvicorn run:app --host 0.0.0.0 --port $PORT`*, Instance = Free.)*
9. **Wait for "Your service is live 🎉"** in the Logs, then open your
   `https://pt-evidence.onrender.com` URL.
10. **Verify** by opening `.../api/status` (should show `"ai":"ready"`). To update
    the site later, just `git add -A && git commit -m "..." && git push`.

---

*Prepared for deployment: functionality unchanged. Only deployment configuration
(`render.yaml`, `.python-version`, `.env.example`) was added, and build artifacts
(compiled `.pyc` files and the local cache DB) were removed from Git tracking.*
