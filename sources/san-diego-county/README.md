# San Diego County source inventory

This folder maps every public body in San Diego County that the watchdog could watch.
It covers bodies that are not in `agencies.yaml` too. Use it when you add an agency
or a body, so you start from a known agenda page.

Agencies move platforms, so check the agenda page before you build a scraper.

## Files

| File | What it holds |
|---|---|
| `bodies.md` | City by city, every board, commission and committee, with its agenda system and whether the watchdog stores it. Also covers the 84 LAFCO special districts, 48 school and college boards, joint powers authorities and state bodies. |
| `yimby-tiers.md` | Each body ranked A to D for housing, land use and transport, with the reason and the cheapest bodies to add. |
| `yimby-tiers.csv` | The same ranking as a table: place, name, tier, lane, stored, why. |
| `watch-list.md` | Each stored body graded watch or not, with the rule, its housing share and the bodies under `skip_extract_bodies`. |

## The count

- 18 cities, 84 special districts, 48 school and college boards, about 25 joint and state bodies.
- San Diego adds 43 boards, 65 maintenance districts, 18 business districts and 55 recreation groups.
- 347 bodies ranked: A 43, B 70, C 85, D 149. Two defunct bodies are marked X.

## Sources and method

- **Bodies:** each city's boards page or agenda system.
- **Districts:** the LAFCO directory of local agencies, then each district's own site.
- **Tiers:** a rule from each body's legal powers, against the policy KB's YIMBY framework.
- **Check:** each tier against the share of housing items in the watchdog's stored records.
- **Unverified rows:** not seen on the body's own page.

## Adding a body

1. Find the body in `bodies.md`, and note its agenda system.
2. If `scrapers/` already reads that system, add the body to `agencies.yaml`.
3. Update the `stored` column here in the same change.
