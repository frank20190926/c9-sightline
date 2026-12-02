# AI workflow story: how a 71/71 "signal" turned out to be a league default

Submission for the JetBrains $1,000 Best AI-Powered Workflow Story bonus prize. The project is [C9 Sightline](README.md), hosted in a PyCharm Professional workspace with shared test configurations and agent rule files. The code was written in local AI coding sessions.

This is a story about one wrong result and what the workflow did about it.

## Setup

The repository has three files that keep AI agents inside the rules, because the hackathon data licence is strict about what leaves the machine.

- `AGENTS.md` lists the hard rules: no GRID data in git, no event-level records in public files, no raw logs pasted into prompts, no Riot artwork. It also repeats the data contract from the official starter repo.
- `.junie/guidelines.md` is the short version prepared for JetBrains coding agents: stdlib only, synthetic test fixtures, run the compliance test before finishing any change under `web/`.
- `.idea/runConfigurations/` holds two shared run configurations, "Run All Tests (Unit + Compliance)" and "Verify FlyQuest Red Backtest (Local GRID)", so the project can be verified inside PyCharm Professional without custom scripts.

Agents never had raw event logs pasted into prompts. They wrote deterministic Python scripts that ran locally on my machine, and only aggregate metrics came back into prompts and into git.

![PyCharm Professional workspace showing .junie/guidelines.md and the shared run configuration](docs/images/01_pycharm_workspace.png)

![PyCharm Professional with the bundled Air plugin panel open on the project](docs/images/02_jetbrains_air.png)

## First version: a result that looked great

The first pipeline version produced habit cards such as "sarie, Lotus defense, Viper toxic screen, 71 of 71 rounds". A team doing the same thing in every round looked like the strongest scouting signal possible. It was in the first demo.

## The check that broke it

I did not trust a perfect ratio, so I added a corpus-wide pass: scan every valid series and compute the same habit for every other team. The scan covered 857 series, and 817 were valid.

The result for that card: 93.6% of Lotus defender rounds with Viper across the corpus contain the same cast in that exact 5 m cell, and 97% counting the neighboring 3×3 cells. The "tell" was the default way to play that spot on that map. Other first-version findings fell the same way: a Bind Viper wall at 24 of 24 was an 83% league default, and a Haven Cypher trapwire at 33 of 43 was something 91.6% of league rounds do during the buy phase anyway. Two more cards, a Pearl sniper kill ratio over 2 maps and a Vyse adaptation that changed between series, were unstable and I removed them.

So the first version was mostly reporting the map. A coach who spent prep time on those cards would have prepared for what every opponent does.

## Rebuild: V2.1 baseline engine

The fix was a change in what counts as a finding. A habit has to beat the league rate for the same map, side, agent, ability and time window, pooled over the 3×3 cell neighborhood. I locked the engineering spec first (`docs/SPEC-V2.1.md`) and built the pipeline in four bounded milestones. Each was checked by the unit and compliance test suite, which is also what the shared PyCharm run configuration runs:

1. Keep off-grid buy-phase casts and attribute them to rounds, with synthetic tests.
2. League baseline, three-tier classification and a backtest verifier that builds a brief only from series on or before a cutoff date.
3. Original vector map generator from walkable occupancy, plus the compliance test as a hard gate.
4. The static coach page that reads one JSON bundle.

Running the shared configuration inside PyCharm 2026.3 caught a real setup bug: PyCharm's unittest runner failed with `Start directory is not importable` until I added `tests/__init__.py`. With that fix, all 30 local synthetic and compliance checks (47 test nodes in PyCharm's runner, 1 real-data class skipped without `STL_DATA_DIR`) pass in one click:

![PyCharm Run tool window executing Run All Tests (Unit + Compliance) on pipeline/baseline.py](docs/images/03_pycharm_tests_pass.png)

The backtest verifier gave the first honest evidence. For FlyQuest Red on Haven defense, frozen on 2026-07-19 and checked against the 2026-07-20 match, two habits held (11 of 12 rounds and 8 of 12) and one did not: a poison cloud used in 73% of earlier rounds, against a 5% league rate, was thrown in 0 of 12 rounds, moved about 25 m. I kept that miss in the demo. It showed the tool can say "adapted" instead of only confirming itself.

## Rolling blind test on all 817 series

One verified match is a case study. I wanted a number for the method, so I wrote a rolling evaluation: for each team and match day, build the brief only from earlier games, then compare it with that team's next match on the map.

Result over 3,014 held-out team-maps, 98 teams and 239 match days:

- 1,746 naive habits in total. 76.2% were filtered out (533 below the prep bar, 797 league defaults).
- 416 focus signals kept, with an average +33.2 pp lift out of sample (56.7% next-match rate against 23.5% for the league).
- The 797 league defaults averaged −3.1 pp (75.4% against 78.5%). They repeat at the league rate, so they carry no information about the opponent.
- All naive habits together: +9.2 pp (62.3% against 53.1%).

About 21% of focus signals adapted in the next match. I put that in the README as a limit.

A leakage bug showed up during the first visual review as well. A pre-match hint for the poison cloud included the post-match destination name ("Garage Window"), which gave away the answer in the "before" view. A follow-up fix updated `pipeline/export_demo.py` and regenerated `web/data/demo_bundle.json` with a neutral pre-match check, and all 34 tests pass.

## Redesign as a printed-style briefing page

The first web page was a dark, neon-style template. It worked and looked like every other esports dashboard. I threw it out and rebuilt the page as a light, warm-paper briefing sheet, aimed at a coach who reads it once before a match.

The light redesign went through repeated independent screenshot reviews by a fresh model session that had not worked on the page. Each failing round listed specific defects, which were fixed before the next round. The final round passed and locked in the light briefing layout.

![Before: first dark neon dashboard template](docs/images/04_before_dark_template.png)

![After: light print-style brief with routine league noise still shown](docs/images/05_after_light_all_casts.png)

![After: light print-style brief with Hide League Defaults & Routine Noise turned on](docs/images/06_after_light_denoised.png)

![Haven pre-match backtest reveal showing 11/12, 8/12 and 0/12 adapted](docs/images/07_after_light_backtest_reveal.png)

## How the work was split

| Job | Workflow role |
|---|---|
| Direction, criteria, final sign-off | Me, deciding in chat; specs drafted by a local AI session |
| Corpus audit (857 series) & editorial redesign | Separate deep-context AI session |
| Pipeline code & tests under guardrails | Local CLI coding agent sessions constrained by `AGENTS.md`; the project is hosted in PyCharm Pro with shared run configurations |
| Independent review of the page & docs | Separate fresh-context sessions across multiple rounds |

I decided what counted as done. The tests and the audit checked that the work met it. The agents did not review their own output.

## What I would repeat and what I would change

Worth repeating:

- Write the licence rules into `AGENTS.md` and `.junie/guidelines.md` first, so no agent has to be told twice.
- Put a compliance test in the test suite, so a public-file mistake fails a command instead of waiting for me to notice.
- Test any perfect-looking number against the whole corpus before showing it.
- Use fresh-context reviewers for visual work. Their findings were specific and checkable.

I would change:

- Run the league-baseline check on day one. The 71/71 card cost a full iteration.
- Test shared IDE run configurations inside the IDE on day one—`unittest discover` passed in a shell even while `tests/__init__.py` was missing for PyCharm's runner.

## Reproduce it

```bash
python3.14 -m unittest discover -s tests -v
python3 -m http.server --directory web 8000
```

The tests run on synthetic fixtures and need no GRID data (the 4 real-data tests are skipped without it). Rebuilding the numbers needs your own copy of the starter data, set through `STL_DATA_DIR`.

- Repository: https://github.com/frank20190926/c9-sightline
- Live demo: https://frank20190926.github.io/c9-sightline/
