# Watch list

Which bodies the watchdog sends to the model, and why. Graded 2026-12-23 over every
body in `data/<slug>/doc-index.json` for the 23 enabled agencies.

## Rule

A body is watched when either test passes:

1. It has a land use, housing or transport power. That is tier A, B or C in
   `yimby-tiers.csv`.
2. 10% or more of its extracted records carry a housing item.

A body that fails both goes under its agency's `skip_extract_bodies` in
`agencies.yaml`. It stays listed and fetched, but it is never sent to the model.
Run `python transforms/extract_structured.py --skip-unwatched` after you add a body,
so its backlog is dropped. A dry run counts the docs first. If you remove a body
from the list, its docs return to the backlog on the next run.

## Columns

- **Housing items:** the share of extracted records with at least one housing item.
- **Keyword hits:** the share of up to 40 sampled docs with two or more land use
  terms, such as rezone, density bonus or dwelling units. Use it when few records
  are extracted.
- Bodies with fewer than 5 docs are left out unless they are unwatched.

## Calls that the numbers alone do not make

- Kept, though low: Carlsbad Senior, Community-Police and Investment Review; Del Mar
  Finance; Encinitas Business; Oceanside Community Relations and
  Utilities; Escondido housing (Hahsm), economic development (Edsm) and utilities
  subcommittees. Each has carried rent, RHNA, ADU or utility capacity items.
- Kept: San Diego Environment and Community and Neighborhood Services committees,
  and the Select Committee on Cost of Living. They hear climate, homelessness and
  Housing Commission items.
- Dropped though high: none.
- Not graded: Poway and Vista hold only Council and Planning, both tier A.

### carlsbad

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| Library Board of Trustees | 65 | 2% of 65 | 0% | no |
| Arts Commission | 56 | 4% of 56 | 0% | no |
| Parks & Recreation Commission | 42 | 3% of 31 | 18% | no |
| Golf Lodging Business Improvement District | 8 | none extracted | 0% | no |
| Tourism Business Improvement District Advisory Board | 7 | 0% of 4 | 0% | no |
| Investment Review Board | 6 | 0% of 6 | 0% | no |
| Special Public Art Advisory Subcommittee | 6 | 0% of 1 | 0% | no |
| Buena Vista Lagoon Joint Powers Committee | 5 | none extracted | 0% | no |
| Agricultural Conversion Mitigation Fee Committee | 2 | 0% of 1 | 0% | no |
| Golf Lodging Business Improvement District Board | 2 | none extracted | 0% | no |
| Special Parks & Recreation Commission | 2 | 0% of 2 | 0% | no |
| Agricultural Conversion Mitigation | 1 | none extracted | 0% | no |
| Buena Vista Lagoon Joint Powers | 1 | none extracted | 0% | no |
| City Council Special Meeting - Citizens of the Year | 1 | 0% of 1 | 0% | no |
| Fire Station 2 Public Art Advisory Subcommittee | 1 | 0% of 1 | 0% | no |
| City Council | 661 | 52% of 662 | 52% | yes |
| Planning Commission | 478 | 86% of 265 | 48% | yes |
| Traffic and Mobility Commission | 168 | 26% of 149 | 8% | yes |
| Housing Commission | 43 | 95% of 43 | 88% | yes |
| City Council Closed | 41 | none extracted | 0% | yes |
| Senior Commission | 34 | 17% of 35 | 3% | yes |
| Historic Preservation Commission | 32 | 52% of 33 | 28% | yes |
| Beach Preservation Commission | 29 | 28% of 29 | 17% | yes |
| Community-Police Engagement Commission | 20 | 25% of 20 | 25% | yes |
| Special Growth Management Citizens Committee | 16 | none extracted | 56% | yes |
| Environmental Sustainability Commission | 13 | 15% of 13 | 0% | yes |
| Independent Redistricting Commission | 8 | 40% of 10 | 38% | yes |
| Traffic Safety & Mobility Commission | 6 | 22% of 63 | 0% | yes |
| Parks and Rec Commission | 5 | none extracted | 40% | yes |

### chula_vista

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City of Chula Vista Planning Commission | 320 | 100% of 1 | 68% | yes |
| City of Chula Vista City Council | 301 | 100% of 4 | 18% | yes |

### coastal

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| CCC | 146 | none extracted | 50% | yes |

### coronado

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City of Coronado City Council | 450 | none extracted | 35% | yes |

### del_mar

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| Lagoon Committee | 38 | 0% of 5 | 11% | no |
| Parks & Recreation Committee | 23 | 0% of 3 | 4% | no |
| Measure Q Citizen Oversight Committee | 22 | 0% of 2 | 0% | no |
| Undergrounding Program Advisory Committee | 22 | 0% of 5 | 5% | no |
| Fire Department Management Governance & Organizational Evaluation City Council Subcommittee | 1 | none extracted | 0% | no |
| City Council | 623 | 62% of 98 | 40% | yes |
| Design Review Board | 230 | 93% of 27 | 75% | yes |
| Planning Commission | 166 | 71% of 24 | 82% | yes |
| CPP - Citizens' Participation Program | 81 | 100% of 16 | 8% | yes |
| Finance Committee | 37 | 75% of 4 | 32% | yes |
| Sustainability Advisory Committee | 29 | 25% of 4 | 21% | yes |
| Traffic & Parking Advisory Committee | 24 | 0% of 2 | 33% | yes |

### el_cajon

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City Council's Downtown Car Show & Downtown El Cajon Property-Based Improvement District Workshop | 4 | none extracted | 0% | no |
| City Council's Fire Department Coverage Workshop | 4 | none extracted | 0% | no |
| Personnel Commission | 1 | none extracted | 0% | no |
| City Council | 626 | 57% of 7 | 51% | yes |
| Planning Commission | 452 | 79% of 14 | 38% | yes |

### encinitas

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| Environmental Commission | 171 | 0% of 47 | 10% | no |
| Parks and Recreation Commission | 146 | 2% of 45 | 0% | no |
| Youth Commission | 137 | 0% of 48 | 0% | no |
| Senior Citizen Commission | 136 | 0% of 23 | 0% | no |
| Commission for the Arts | 84 | 2% of 42 | 0% | no |
| Arts Commission | 69 | 100% of 1 | 0% | no |
| Urban Forest Advisory Committee | 25 | 0% of 20 | 0% | no |
| Public Health and Safety Commission | 19 | 0% of 13 | 5% | no |
| Cultural Tourism Committee | 14 | 0% of 15 | 0% | no |
| Encinitas Ranch Golf Authority | 13 | 0% of 2 | 0% | no |
| Skate Feature Committee | 8 | 0% of 8 | 0% | no |
| School District Liaison Committee | 6 | 0% of 6 | 0% | no |
| Senior Commission | 4 | none extracted | 0% | no |
| Commission for the Arts Regular Meeting | 3 | none extracted | 0% | no |
| Cannabis Lottery | 2 | none extracted | 50% | no |
| Leucadia Oaks Native Plant Demonstration Garden Community | 2 | none extracted | 0% | no |
| Parks and Recreation Commission Special Meeting - Parks Tour | 2 | none extracted | 0% | no |
| City Council | 612 | 37% of 163 | 28% | yes |
| Planning Commission | 357 | 84% of 61 | 88% | yes |
| San Dieguito Water District | 185 | 0% of 1 | 0% | yes |
| Zoning Administrative | 130 | 100% of 4 | 79% | yes |
| Mobility and Traffic Safety Commission | 89 | 0% of 16 | 8% | yes |
| Traffic and Public Safety Commission | 68 | 0% of 4 | 8% | yes |
| Zoning Administrative Hearing | 27 | 100% of 4 | 77% | yes |
| Regular City Council | 20 | 0% of 1 | 40% | yes |
| Business Commission | 14 | 40% of 10 | 29% | yes |
| City Council & Planning Commission | 10 | none extracted | 90% | yes |
| Zoning Administrative Hearings - Audio Only | 8 | none extracted | 62% | yes |
| Board of Appeals | 7 | 100% of 2 | 57% | yes |
| City Council Meeting - Climate Action Plan | 6 | none extracted | 50% | yes |
| City Council Meeting - Homeless Action Plan | 6 | none extracted | 67% | yes |
| City Council Meeting Budget Workshop | 6 | none extracted | 17% | yes |
| City Council Meeting-Closed | 6 | none extracted | n/a | yes |
| Housing Authority | 6 | 100% of 2 | 50% | yes |
| Mobility & Traffic Safety Commission | 6 | 0% of 1 | 0% | yes |
| SDWD | 6 | none extracted | 0% | yes |
| San Dieguito Water District - Closed Session | 6 | 0% of 1 | 0% | yes |
| City Council Meeting - Closed Session | 5 | none extracted | 20% | yes |

### escondido

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| Library Board of Trustees | 67 | 0% of 9 | 0% | no |
| Pacsm | 59 | none extracted | 0% | no |
| Public Art Commission | 44 | 0% of 9 | 0% | no |
| Budget Subcommittee | 29 | 0% of 3 | 0% | no |
| Ccsm | 10 | none extracted | 0% | no |
| Bocsm | 9 | none extracted | 0% | no |
| Cssm | 8 | none extracted | 0% | no |
| Rms | 4 | none extracted | 0% | no |
| City Council | 152 | 82% of 28 | 42% | yes |
| Planning Commission | 107 | 86% of 21 | 79% | yes |
| Edsm | 33 | none extracted | 0% | yes |
| Transportation Commission | 21 | none extracted | 21% | yes |
| Asohm | 12 | none extracted | 0% | yes |
| Hahsm | 12 | none extracted | 0% | yes |
| Utilities Subcommittee | 10 | 0% of 4 | 0% | yes |

### imperial_beach

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City of Imperial Beach City Council | 299 | 100% of 4 | 48% | yes |

### la_mesa

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City of La Mesa City Council | 398 | 100% of 6 | 41% | yes |
| City of La Mesa Planning Commission | 213 | none extracted | 50% | yes |

### lemon_grove

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| Special Joint Meeting - City Council & School Board | 2 | 0% of 2 | 0% | no |
| Regular City Council | 26 | 100% of 9 | 12% | yes |

### national_city

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City of National City Regular City Council | 770 | 38% of 8 | 28% | yes |

### nctd

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| NCTD Regular Board | 21 | 94% of 18 | 52% | yes |
| NCTD MSPBD Committee | 5 | 0% of 1 | 0% | yes |
| NCTD PAF Committee | 5 | 0% of 4 | 0% | yes |

### oceanside

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| Library Board of Trustees | 262 | 1% of 258 | 2% | no |
| Harbor and Beaches Advisory Committee | 244 | 1% of 218 | 0% | no |
| Police and Fire Commission | 167 | 0% of 120 | 6% | no |
| Citizen Investment Oversight Committee | 160 | 0% of 152 | 0% | no |
| Arts Commission | 141 | 1% of 162 | 0% | no |
| Measure X Citizen Oversight Committee | 126 | 0% of 26 | 11% | no |
| Parks and Recreation Commission | 112 | 0% of 84 | 0% | no |
| Buena Vista Lagoon Joint Powers Committee | 28 | 0% of 30 | 0% | no |
| City Council | 3968 | 24% of 3914 | 18% | yes |
| Planning Commission | 1822 | 70% of 1875 | 49% | yes |
| Utilities Commission | 741 | 1% of 509 | 2% | yes |
| Housing Commission | 272 | 88% of 280 | 28% | yes |
| Downtown Advisory Committee | 268 | 86% of 288 | 49% | yes |
| Historic Preservation Advisory Commission | 160 | 51% of 160 | 22% | yes |
| Economic Development Commission | 134 | 31% of 125 | 42% | yes |
| Manufactured Home Fair Practices Commission | 112 | 84% of 114 | 8% | yes |
| Community Relations Commission | 37 | 12% of 34 | 3% | yes |

### poway

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City Council | 27 | 40% of 25 | 48% | yes |

### san_diego

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| Budget & Government Efficiency Committee | 182 | none extracted | 0% | no |
| Public Safety Committee | 158 | none extracted | 0% | no |
| Economic Development & Intergovernmental Relations Committee | 125 | none extracted | 5% | no |
| Rules Committee | 114 | 0% of 2 | 0% | no |
| Audit Committee | 107 | 0% of 1 | 0% | no |
| Budget Review Committee | 25 | none extracted | 0% | no |
| Ad Hoc Committee on the Recruitment of the Executive Director of the Commission on Police Practices | 4 | none extracted | 0% | no |
| City Council | 2786 | 76% of 33 | 25% | yes |
| Planning Commission | 951 | 100% of 15 | 71% | yes |
| Housing Commission | 846 | none extracted | 61% | yes |
| Active Transportation and Infrastructure Committee | 225 | 0% of 2 | 0% | yes |
| Land Use and Housing Committee | 178 | 100% of 2 | 28% | yes |
| Environment Committee | 151 | 100% of 2 | 0% | yes |
| Community and Neighborhood Services Committee | 115 | 100% of 1 | 8% | yes |
| Select Committee on Addressing Cost of Living | 37 | none extracted | 3% | yes |
| Agenda | 12 | none extracted | 33% | yes |
| Monday Agenda | 12 | none extracted | 75% | yes |
| Monday Agenda Revised Added S400 | 11 | none extracted | 45% | yes |
| Tuesday Agenda Revised Added S500-S505 | 7 | none extracted | 29% | yes |
| Monday Agenda Revised Added S400-S401 | 5 | none extracted | 40% | yes |
| Tuesday Agenda Revised Added S500-S506 | 5 | none extracted | 20% | yes |

### san_marcos

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City Council | 136 | 16% of 157 | 52% | yes |
| City Council Meeting - Closed Session | 16 | none extracted | 0% | yes |

### sandag

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| SANDAG Board of Directors | 1125 | 20% of 864 | 10% | yes |
| SANDAG Transportation Committee | 441 | 18% of 325 | 12% | yes |
| SANDAG Regional Planning Committee | 117 | 57% of 63 | 18% | yes |

### santee

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City Council | 140 | 50% of 10 | 38% | yes |

### sd_cpg

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| North Park Planning Group | 154 | none extracted | 22% | yes |
| La Jolla Planning Group | 131 | none extracted | 42% | yes |
| Otay Mesa-Nestor Planning Group | 75 | none extracted | 22% | yes |
| Linda Vista Planning Group | 72 | 100% of 1 | 85% | yes |
| University Planning Group | 68 | none extracted | 65% | yes |
| Navajo Planning Group | 66 | none extracted | 58% | yes |
| Peninsula Planning Group | 65 | none extracted | 72% | yes |
| College Area Planning Group | 63 | none extracted | 42% | yes |
| Mission Beach Planning Group | 63 | none extracted | 48% | yes |
| Rancho Bernardo Planning Group | 62 | none extracted | 25% | yes |
| Eastern Area Planning Group | 61 | none extracted | 20% | yes |
| Normal Heights Planning Group | 61 | none extracted | 30% | yes |
| Clairemont Mesa Planning Group | 59 | none extracted | 40% | yes |
| Mira Mesa Planning Group | 58 | none extracted | 28% | yes |
| Community Planners Committee | 56 | none extracted | 35% | yes |
| Kensington-Talmadge Planning Group | 56 | none extracted | 38% | yes |
| Pacific Beach Planning Group | 55 | none extracted | 48% | yes |
| Del Mar Mesa Planning Group | 53 | none extracted | 55% | yes |
| City Heights Planning Group | 49 | none extracted | 10% | yes |
| Carmel Valley Planning Group | 48 | none extracted | 38% | yes |
| Midway-Pacific Highway Planning Group | 47 | none extracted | 28% | yes |
| Uptown Planning Group | 47 | 0% of 2 | 38% | yes |
| Downtown Planning Group | 46 | none extracted | 30% | yes |
| Otay Mesa Planning Group | 45 | none extracted | 40% | yes |
| Skyline Paradise Hills Planning Group | 42 | none extracted | 22% | yes |
| Scripps Miramar Ranch Planning Group | 39 | 0% of 1 | 8% | yes |
| Southeastern San Diego Planning Group | 39 | none extracted | 28% | yes |
| Chollas Valley Planning Group | 37 | none extracted | 39% | yes |
| Tierrasanta Planning Group | 36 | none extracted | 39% | yes |
| Kearny Mesa Planning Group | 32 | none extracted | 0% | yes |
| Mission Valley Planning Group | 31 | none extracted | 32% | yes |
| Serra Mesa Planning Group | 25 | 100% of 1 | 8% | yes |
| Greater Golden Hill Planning Group | 23 | none extracted | 43% | yes |
| Torrey Hills Planning Group | 22 | none extracted | 5% | yes |
| Torrey Pines Planning Group | 22 | none extracted | 27% | yes |
| Carmel Mountain Ranch Planning Group | 17 | none extracted | 12% | yes |
| Ocean Beach Planning Group | 13 | none extracted | 31% | yes |
| Rancho Peñasquitos Planning Group | 13 | none extracted | 31% | yes |
| Barrio Logan Planning Group | 12 | none extracted | 17% | yes |
| Old Town San Diego Planning Group | 8 | none extracted | 0% | yes |
| San Ysidro Planning Group | 7 | none extracted | 14% | yes |

### sdcounty

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| SD County Board of Supervisors | 362 | 100% of 8 | 32% | yes |
| SD County Board of Supervisors - Land Use | 249 | 100% of 7 | 65% | yes |

### solana_beach

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| Parks & Recreation | 117 | none extracted | 0% | no |
| Budget & Finance | 88 | none extracted | 3% | no |
| Public Arts Commission | 85 | 0% of 3 | 0% | no |
| Business Liaison Council | 31 | none extracted | 0% | no |
| School Relations | 30 | none extracted | 0% | no |
| Fire Department Governance & Organizational Evaluation Council | 5 | none extracted | 0% | no |
| School Relations CANCELLED | 1 | none extracted | 0% | no |
| Closed City Council | 238 | none extracted | 0% | yes |
| Regular City Council | 219 | 100% of 1 | 36% | yes |
| Climate Action | 98 | none extracted | 6% | yes |
| View Assessment | 71 | none extracted | 12% | yes |
| Special City Council | 48 | none extracted | 15% | yes |
| City Council | 24 | 79% of 19 | 17% | yes |
| City Council Closed Session | 14 | 0% of 14 | 0% | yes |

### vista

| Body | Docs | Housing items | Keyword hits | Watch |
|---|---|---|---|---|
| City Council | 48 | 12% of 17 | 8% | yes |
| Planning Commission | 7 | 67% of 6 | 29% | yes |
