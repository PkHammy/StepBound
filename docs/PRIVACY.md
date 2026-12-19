# StepBound data contract

StepBound turns your daily step count into in-game coins. That is the only thing it needs from your
fitness account. The live version of this contract is served at `GET /api/oauth/data-contract`, and
the settings screen shows the same contract.

## What we collect

| Data | Status | Detail |
| --- | --- | --- |
| Daily step counts | **ON** | One total per calendar day (your local day), for the last 7 days on each sync. |

We store one number per day per provider (in the step ledger) and the coins it earned. We do not
store minute-by-minute steps, workouts, or anything else from your account.

## What we never request

| Data | Status |
| --- | --- |
| Location / GPS | **NEVER REQUESTED** |
| Heart rate | **NEVER REQUESTED** |
| Sleep | **NEVER REQUESTED** |

We never ask Google for the location, sleep, or health-metrics (heart rate, SpO2, HRV, weight...)
permissions, so we cannot read that data.

## Being honest about the permission we do ask for

Fitbit data is now read through the **Google Health API**. Google turned off the old Fitbit Web API
on 2 November 2026. Google has **no steps-only permission**. Steps are part of one permission:

`https://www.googleapis.com/auth/googlehealth.activity_and_fitness.readonly`

That is the narrowest permission that includes steps, and it is the only one we request. Google's
consent screen will say it lets StepBound read your "activity and fitness" data. Technically, that
permission would also allow reading:

* exercise sessions, distance, floors, altitude, speed, cadence, stride length, swim lengths
* calories, active minutes, Active Zone Minutes, sedentary periods, VO2 max
* **time and calories in heart-rate zones** (derived from heart rate, though not your heart rate
  itself, which needs a separate permission we never ask for)

StepBound's code only ever calls one endpoint: the daily step total
(`users/me/dataTypes/steps/dataPoints:dailyRollUp`). It never calls any other data type. The
permission is broader than what we use because Google does not offer anything narrower.

If you untick the activity permission on Google's consent screen, StepBound immediately revokes the
grant it received and does not keep any tokens.

## How tokens are handled

* Access and refresh tokens are encrypted at rest (Fernet, key held only on the server).
* Tokens are never sent to your browser and never appear in any API response.
* The OAuth sign-in uses PKCE (S256) and a random `state` value kept in a 10-minute signed cookie,
  so a forged or replayed callback is rejected.
* Your StepBound session is a signed, HttpOnly cookie containing only your user id.

## Disconnecting

`Disconnect` (`DELETE /api/oauth/{provider}`):

1. Asks Google to revoke StepBound's access (best effort: if Google is unreachable we still
   continue, and you can also remove access at https://myaccount.google.com/connections).
2. Deletes the stored tokens and the connection record.
3. Keeps your step and coin history, so your game progress is not lost.

## Development-only mock provider

When `ENABLE_MOCK_PROVIDER` is on (local development only), a `mock` provider and email-only
`dev-login` are available. The mock provider connects to nothing and stores no tokens; you type the
step totals yourself. Both are disabled (404) when the flag is off.
