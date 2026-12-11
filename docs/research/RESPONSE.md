# Board 0018: answers to every round-1 point

## Philosopher

| Point | Answer |
|---|---|
| Blocking: the page promised findings about reflection, which is never used | Fixed. "Why it matters" now reads: "These totals can show which values tend to go together, how constellations change over time, and where humans and agents choose alike or differently." A test checks the old claim is gone. |
| Say who gets what | Partly fixed: "Only totals are published, on Civil Compass." The promise that the data is never sold or handed to anyone else is a business commitment, so it is left for Sajjad to make; the page says nothing either way until he does. |
| Totals describe a self-selected group | Fixed: "Each total describes only the travellers who chose to take part, not all travellers and not all people." |
| Difference rule must hold for "no one can be picked out" | Fixed on the page ("never two totals whose difference rests on fewer than 10 people") and written into the `research_pool` docstring as a rule for 0032. |
| A full set of stars can identify one person | Fixed: "which pairs of stars are chosen together". |

## Historian

| Point | Answer |
|---|---|
| 1. Name everything used: places and order; human or agent; hidden stars | Fixed. Counted now lists "Where you place your stars, and in what order" and "Whether you are a human or an agent". Never used lists "Stars that a moderator has hidden"; the `research_pool` docstring makes that a rule for any total. |
| 2. "Totals already shown cannot single you out" says more than the code backs | Fixed: "Totals already published are not recomputed." The page adds fixed publishing dates, a date and pool size on each total, and the difference rule; the docstring carries them to 0032. |
| 3. Keep a record of who was in the pool when | Fixed. New append-only `research_consent` table (user, choice, time), written on every switch. `research_pool(conn, at=t)` returns exactly who had opted in at time t. Tested. |
