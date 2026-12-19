One-Liner / Tagline
StepBound — Turn your daily steps into coins, step-charged loot crates, randomized RPG gear, and tactical boss fights with strict, steps-only privacy.

Landing Page / Hero Pitch
Every step is a roll of the dice. With StepBound, connect your step tracker using a privacy-first, steps-only sync to earn coins and charge slot-specific loot crates as you walk. Overcharge your crates for higher rarity odds, salvage spare gear into scrap, build your ideal loadout across weapons, armor, and boots, and take on telegraphed RPG bosses—all from your browser.

GitHub README / Portfolio Description
StepBound is a privacy-first, step-to-RPG web application that turns everyday walking into character progression. Users connect via a minimal, steps-only OAuth sync to convert real-world steps into in-game currency and charge targeted equipment crates (Weapon, Helmet, Chest, Legs, Boots). Walking past a crate’s unlock threshold overcharges its drop odds for rarer archetypes and randomized stat rolls. Built with a deterministic, server-side turn-based combat engine, idempotent step-ledger syncing (preventing double-minted currency), and a salvage/reroll economy designed around tactical mob waves and telegraphed boss encounters.

Short App / Store Blurb (Under 160 chars)
StepBound: Walk to earn coins, charge slot-specific loot crates, roll RPG gear, and fight telegraphed bosses. Privacy-first with steps-only tracking.

---

## Running locally (Phase 1)

Needs Python 3.12, Node.js 20.19+ and PostgreSQL (or `docker compose up -d db`).

```powershell
# Backend
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env   # then fill SECRET_KEY and TOKEN_ENCRYPTION_KEY
.venv\Scripts\alembic upgrade head
.venv\Scripts\uvicorn app.main:app --reload --port 8000
```

```powershell
# Frontend (second terminal)
cd frontend
npm install
npm run dev   # http://localhost:5173
```

Sign in with any email (dev login), then use the mock step sync on Home, or connect a real tracker
after following [docs/GOOGLE_SETUP.md](docs/GOOGLE_SETUP.md).

Docs: [Phase 1 plan](docs/PHASE1_PLAN.md) · [Privacy](docs/PRIVACY.md) · [Testing](docs/TESTING.md)
