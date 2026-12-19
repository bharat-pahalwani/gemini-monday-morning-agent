# Setup guide: do this before Saturday

**Gemini 4 Build Day** · Sat 19 Dec · Quad AI, HSR Layout, Bengaluru

Setup has two parts, so you can start right now:

- **Part A (do it now, about 15 min, no credit needed):** get your free Gemini key, get the starter code and chat with your first agent.
- **Part B (when your $5 credit arrives, about 10 min):** turn on billing with the credit and put your agent live on the internet.

You only need a laptop, a browser and a Google account. **Nothing to install**, because everything runs in your browser.

---

# Part A: do it now 🚀

## A1. Get your Gemini API key (free)

1. Go to [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
2. Click **Create API key**. Let AI Studio create it in **its own default project**. That keeps Gemini on the **free tier**, so it never touches your credit.
3. Copy the key and keep it private. **Never post it in the group or put it on GitHub.**

## A2. Create a Google Cloud project

1. Go to [console.cloud.google.com](https://console.cloud.google.com).
2. Click the project picker at the top, then **New project**.
3. Name it something like `gemini4-yourname`, then click **Create**. If it asks about billing, skip it for now (that's Part B).
4. Note your **Project ID** (shown under the project name, for example `gemini4-priya-482913`).

## A3. Open Cloud Shell and get the starter code

1. In [console.cloud.google.com](https://console.cloud.google.com), select your new project at the top.
2. Click the **>_** icon (top right) to open **Cloud Shell**, a terminal in your browser. Click **Authorize** if it asks.
3. Copy and paste this, then press Enter:

```bash
git clone https://github.com/OSCode-Community/gemini4-build-day-starter.git gemini4-starter
cd gemini4-starter
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

The install takes a minute or two.

## A4. Add your keys

```bash
cp .env.example .env
nano .env
```

In the editor:
- Replace `paste-your-gemini-api-key-here` with your key from A1.
- Replace `your-project-id` with your Project ID from A2.

Save with **Ctrl+O**, then **Enter**, and exit with **Ctrl+X**.

## A5. Chat with your first agent 💬

```bash
adk web --port 8080 agents
```

Then click **Web Preview** (the eye-shaped icon at the top of Cloud Shell) → **Preview on port 8080**. Pick **`my_agent`** in the top-left drop-down and say hi.

If it replies, **Part A is done!** 🎉 Press **Ctrl+C** in Cloud Shell to stop it.

---

# Part B: when your credit arrives 💳

> 🔜 **The $5 credit link or code will be shared in the participants' WhatsApp group.** Do Part B as soon as it's out, tonight if possible.

## B1. Redeem your $5 credit

1. Open the credit link we share, signed in with the same Google account.
2. Accept the terms. This creates a **billing account** that holds your $5 credit. You **don't need a credit card**.

## B2. Link your project to the credit

1. In [console.cloud.google.com](https://console.cloud.google.com), select your project, then go to **☰ Menu → Billing**.
2. If it says the project has no billing account, click **Link a billing account** and pick the one from B1.

## B3. Set a $5 budget alert (2 minutes, please don't skip)

1. Go to **☰ Menu → Billing → Budgets & alerts → Create budget**.
2. Name: `Build Day`. Under **Projects**, pick your project, then click **Next**.
3. Budget type: **Specified amount**, amount **$5**, then click **Next**.
4. Leave the alerts at **50%, 90% and 100%**, then click **Finish**.

## B4. One-time cloud setup

Open Cloud Shell again, then:

```bash
cd gemini4-starter && source .venv/bin/activate
./setup.sh
```

It turns on the services you need and stores your API key safely. If it asks to enable an API, type **y**. Wait for **All set!**

## B5. Put your agent live 🚀

```bash
./deploy.sh agents/my_agent
```

- The first deploy takes **3–5 minutes**.
- If it asks *"Allow unauthenticated invocations?"*, type **y**.
- At the end you'll see **`Your agent is live: https://...`**

Open that link, pick **`my_agent`** in the top-left drop-down, and say hi. If it replies, **you're all set for Saturday!** 🎉

---

## ✅ Done checklist

**Part A (now)**
- [ ] Gemini API key created in AI Studio
- [ ] Project created
- [ ] Starter code in Cloud Shell, `.env` filled in
- [ ] `my_agent` replies in Web Preview

**Part B (when the credit arrives)**
- [ ] $5 credit redeemed and linked to your project
- [ ] $5 budget alert set
- [ ] Test agent live at a link and replying

Reply **"part A done ✅"** and later **"setup done ✅"** in the participants' group.

## Stuck?

| What you see | What to do |
|---|---|
| `Billing account not configured` or `billing is disabled` | You haven't done Part B yet, or the project isn't linked to the credit. Redo B2. |
| `PERMISSION_DENIED` | Run `./setup.sh` again. It's safe to repeat. |
| `adk: command not found` | Run `source .venv/bin/activate`, then try again. |
| Web Preview shows an error page | Check `adk web --port 8080 agents` is still running in Cloud Shell. |
| The agent replies with an error | Your API key is wrong. Fix it with `nano .env` and try again (after Part B, also run `./setup.sh` and deploy again). |
| Cloud Shell closed and you lost your place | Open it again, run `cd gemini4-starter && source .venv/bin/activate`, and carry on. |
| Something else | Post a screenshot in the participants' group and we'll help. |

See you Saturday! 💙
