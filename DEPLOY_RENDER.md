# Deploy NirmaanNetra AI on Render (free)

You get a public HTTPS link like `https://nirmaannetra-xxxx.onrender.com` — phones can use camera & GPS on it.

## 1. Put the code on GitHub
1. Create a free account at https://github.com and click **New repository** → name `nirmaannetra` → **Private** → *Create* (don't add a README).
2. In a terminal inside the project folder (the one with `manage.py`):
   ```bash
   git init
   git add .
   git commit -m "NirmaanNetra AI"
   git branch -M main
   git remote add origin https://github.com/<your-username>/nirmaannetra.git
   git push -u origin main
   ```
   (`.gitignore` already leaves out the database, uploaded photos and generated models.)

## 2. Create the service on Render
1. Sign up at https://render.com with **"Sign in with GitHub"**.
2. Click **New → Blueprint**, choose the `nirmaannetra` repository (allow Render to access it if asked).
3. Render reads `render.yaml` and shows one **free** web service `nirmaannetra`. Click **Apply / Deploy Blueprint**.
4. Open the service → **Logs**. The first build takes about **5–10 minutes** (installs the AI libraries, then builds the demo).
   It is finished when you see `Done: 23 sites · … photo sets` and then `Your service is live 🎉`.

## 3. Use it
- Open the link shown at the top of the service page. Sign in with `ddo` / `demo1234` (all demo users are on the login page).
- Talati on a phone: open `https://<your-link>/field/` → sign in as `talati_gadhada` → **Allow location** and **camera**.
- Demo on a laptop far from Botad: `https://<your-link>/field/?demo=1` shows the demo-GPS switch.

## Good to know (free plan)
- **Sleeps after 15 minutes without visitors**; the next visit waits ~1 minute while it wakes. Open the link a minute before presenting.
- **Every restart returns to the fresh demo data** (the free plan has no permanent disk). Photos uploaded during a demo disappear when it sleeps or redeploys.
- It runs on a small CPU share: checking a 3-photo set takes several seconds.
- **The demo passwords are public** (they are on the login page). Fine for judging; don't put real data on it.
- **Update the site:** `git add . && git commit -m "update" && git push` → Render rebuilds automatically.

## If something goes wrong
| Problem | Fix |
|---|---|
| Build fails while creating the demo | Service → **Environment** → set `NN_DEMO_WORKS` to `10` → **Manual Deploy → Deploy latest commit** |
| "Bad Request (400)" on your own domain | Environment → add `NN_ALLOWED_HOSTS` = `your.domain.com` |
| Page has no styling | Check the build log shows `collectstatic` finished; redeploy |
| Phone doesn't ask for location | Use the `https://` link; tap 🔒 → Site settings → Location → Allow |

## Manual setup (instead of Blueprint)
New → **Web Service** → pick the repo → Runtime **Python 3**, Instance **Free**,
Build command `./build.sh`, Start command `gunicorn nirmaannetra.wsgi:application --workers 1 --threads 4 --timeout 120`,
Environment: `PYTHON_VERSION` = `3.12.8`, `NN_SECRET_KEY` = any long random text.
