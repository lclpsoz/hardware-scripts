# Steps gamification (idea, not built)

Ideas from 2026-11-29 for rewarding walking beyond the goal on the steps page ([12-sedentary-reminders.md](12-sedentary-reminders.md)). Nothing is built yet. Open questions are at the end.

## Goal

Walking more than the required steps in a block earns credit (a "buffer") that can be spent later, for example on a movie without reminders. Late-night exercise (speed cycling) should still count and carry to the next day.

## 1. Earning: counting blocks

Use the merged per-minute series (`/api/minutes`). A rolling window would count the same steps several times, so use non-overlapping blocks:

- **Fixed blocks**: the day is cut into 3-minute blocks. Each block above the goal earns `floor((steps - goal) / 100)` units. Simple, but a burst split across two blocks loses some credit.
- **Greedy blocks**: a block starts at the first step after a rest and closes 3 minutes later. Fairer, and fits the Walk button, which already marks a session.
- **Credit per step above pace**: pay `max(0, steps_in_minute - 100/3)` per minute. Smooth, no edge effects; the 100-step tiers become labels only.

Example rate: about 50 extra steps = 1 min of buffer (3k extra steps = 60 min). A movie may cost half price (60 min of buffer buys 120 min). Make the ratio a setting.

## 2. Spending

- **Movie mode**: a "Use X min" button that mutes reminders and phone alarms for that time, reusing the snooze mechanism. The sitting timer keeps counting, like today's snooze.
- Spending can stop early and give back the rest.
- The button shows what the buffer can buy right now.

## 3. Carrying to the next day

Options that can be mixed:

- **Night rollover**: the day ends at 04:00, so a late workout counts for "today" and still carries over.
- **Partial carry**: keep 50% of the unspent buffer, capped (for example 120 min).
- **Expiry**: unspent buffer lasts 36 hours.
- **Separate wallets**: "today" credit expires at midnight, "banked" credit carries over; today's spends first.

Cycling makes no phone steps. Credit it through a **Workout** button or a Gadgetbridge heart-rate trigger (for example 10 min above a set heart rate = 1,000 steps).

## 4. Optional game layers

- **Combo**: consecutive blocks over the goal raise a multiplier (1.0x, 1.2x, 1.5x); a rest block resets it.
- **Daily quests**: for example "3 blocks over 400" or a 20-minute block run, with a bonus.
- **Streak days**: days in a row with at least one block over the goal; a missed day never costs buffer.
- **Personal records**: best block, best day, with an ntfy message when broken.

## 5. The bar that keeps growing

Today the bar stops at the goal, and the rolling window loses steps again after a burst. Options:

- **Tier hold**: the bar scale is the next 100 mark above the highest block in the last N minutes (reaching 400 keeps 500 as the target and the celebration for the `goal_celebrate_s` time). Resets after you stop.
- **Session bar during a walk**: while Walk or fast mode is active, show cumulative steps since it began (300, 400, 500, ...). The rolling window still decides reminders.
- **Two bars**: keep the window bar and add a "blocks today" counter with credit earned.

Preferred: tier hold plus the session bar.

## Suggested build order

1. Greedy blocks, credit stored per day in `/data`.
2. The buffer wallet, 04:00 rollover, 50% carry capped at 120 min.
3. A "Use X min" movie button reusing the snooze mechanism.
4. The growing bar with tier hold.
5. Combos and quests later.

## Open questions

- Real values now: goal, window length and block length (docs say 200 steps in 5 min; the owner mentioned 300 in 3 min).
- Should a late workout count through steps only, or also through a Workout button or heart rate?
- Movie mode: no interruptions at all, or no reminders but phone alarms still come?
- Ratio and caps as settings, or fixed to start?
- Next step once chosen: an HTML mock-up of the page layout to compare.
