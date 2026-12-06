# Hosting the public demo

Three tested options: **Vercel** (with a free Neon Postgres), **Hugging Face Spaces** or **Render** (Docker).

The server is one Docker container. With `ENABLE_TRY=1` (the default in the Dockerfile) every profile in
`businesses/` gets a public page:

```
https://YOUR-HOST/try/infinity-dental
https://YOUR-HOST/try/dr-hass-clinic
https://YOUR-HOST/try/dermaesthetica
...
```

Each visitor gets a private chat (a cookie), so prospects never see each other's messages.
The staff dashboard at `/` shows every chat; protect it with `DASHBOARD_PASSWORD`.

## Settings (secrets)

| Name | Value |
| --- | --- |
| `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` | The AI key. Use a **paid** key for a public demo: the free Gemini tier allows about 15 requests a minute, which two or three people testing at once will use up. |
| `GEMINI_MODEL` | e.g. `gemini-flash-lite-latest` (fast and cheap) |
| `GEMINI_THINKING` | `minimal` |
| `DASHBOARD_PASSWORD` | Password for the staff dashboard and `/api/routes` (any user name) |
| `TRY_MSGS_PER_VISITOR` | Messages per chat, default 25 |
| `TRY_MSGS_PER_IP_DAY` | Messages per connection per day, default 80 |
| `TRY_MSGS_PER_DAY` | Messages across the whole demo per day, default 800 (your cost ceiling) |
| `WHATSAPP_*` | Only for real WhatsApp testing; see [WHATSAPP_TEST_SETUP.md](WHATSAPP_TEST_SETUP.md) |

Rough cost: one customer message is 1–4 model calls. On a "flash-lite" model 800 messages a day is well under
a dollar; on Claude Sonnet budget a few dollars. Set a monthly spend limit in the provider's console as well.

## Vercel (free Hobby plan)

Vercel runs the app as serverless functions with no lasting disk, so chats are kept in a free Postgres
database instead (set `DATABASE_URL`; each business gets its own schema).

1. Push this repository to GitHub.
2. <https://vercel.com/new> → **Import** the repository. Framework preset: **Other**. Leave build settings empty
   (`vercel.json` and `requirements.txt` already describe the app). Don't deploy yet if it offers.
3. Project → **Storage** → **Create Database** → **Neon** (Postgres, free) → connect it to the project.
   This adds `DATABASE_URL` to the project's environment by itself.
4. Project → **Settings → Environment Variables**: add `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_THINKING`,
   `DASHBOARD_PASSWORD` and `ENABLE_TRY=1`.
5. **Deployments → Redeploy**. The address is `https://<project>.vercel.app/try/<slug>`.

Each AI reply can take 5–30 seconds; `vercel.json` allows up to 60. The Meta webhook URL is
`https://<project>.vercel.app/webhook`.

## Hugging Face Spaces (free)

1. <https://huggingface.co/new-space> → SDK **Docker** → blank template. Public visibility (Private Spaces
   need a login, which prospects won't have).
2. Push this repository to the Space (or connect it to the GitHub repo):

   ```bash
   git remote add space https://huggingface.co/spaces/YOUR-NAME/whatsapp-ai-agent
   git push space main
   ```

   The Space's README needs this header at the top (Hugging Face reads it):

   ```yaml
   ---
   title: WhatsApp AI agent demo
   sdk: docker
   app_port: 7860
   ---
   ```

3. **Settings → Variables and secrets**: add the secrets from the table above.
4. The address is `https://YOUR-NAME-whatsapp-ai-agent.hf.space/try/<slug>`.

Free Spaces sleep after 48 hours without visits and wake on the next visit (about 30 seconds). Chats are
stored in the container and reset when it restarts, which is fine for a demo.

## Render

New → **Web Service** → connect the GitHub repo → Runtime **Docker**. Render passes `PORT` itself.
Add the secrets under **Environment**. The free plan sleeps after 15 minutes idle (about a minute to wake);
the Starter plan stays awake. For the WhatsApp webhook use a plan that stays awake, or Meta's messages wait
for the wake-up.

## Adding a business

Copy one of the files in `businesses/`, change the name, services (with prices), locations, hours, FAQ,
rules and examples, and keep `demo_note` and `source` honest about where the details came from.
Run `python3 -m pytest` (it validates every profile) and redeploy.
