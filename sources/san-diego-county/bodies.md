# Every public body in San Diego County's cities

This is a city-by-city inventory for each of the 18 cities. It covers every board, commission and committee that meets in public, and whether the watchdog stores it. It also covers all 84 special districts, every school and college board, and the joint authorities that serve each city.

Nothing here changes the watch list. It records places to watch.

## The short answer

The watchdog already covers the big decisions in most cities. These are the gaps that matter for housing, land use and transport.

| City | Body not stored | Why it matters |
|---|---|---|
| San Marcos | Planning Commission | Land use, zoning and subdivisions in a fast-growing city |
| National City | Planning Commission | Same; only Council is stored |
| Solana Beach | View Assessment Commission | Rules on view claims against new projects; it can cut a home's height |
| Imperial Beach | Design Review Board | Reviews projects against the coastal plan; Council itself sits as the planning commission |
| La Mesa | Design Review Board, Mobility Commission, Community Parking Commission, two permit-process subcommittees | Design, streets, parking and permit speed |
| Chula Vista | Housing and Homelessness Advisory Commission, Mobilehome Rent Review Commission, Traffic Safety Commission | Housing policy and rents in the second-largest city |
| Coronado | Planning and Design Commission, Board of Appeals | The merged commission will hear objective design standards in early 2027 |
| Vista | Traffic Commission, Mobile Home Park Review Board, Homelessness Commission | Streets, mobile home rents, homelessness spending |
| San Diego | Mobility Board, La Jolla Shores Planned District Advisory Board, 5 parking district boards, Technical Advisory Ad Hoc Committee | Mobility plans, coastal design review, parking money, permit process |
| Del Mar | Shores Park Master Plan committee; 22nd District Agricultural Association | A city-owned site; the state fairgrounds board the city is pressing for housing |

The larger gap is the districts behind every city. Water and sewer districts set connection fees and issue the will-serve letter each project needs. None is watched. Helix, Otay, Padre Dam, Vallecitos, Vista Irrigation, Olivenhain, Leucadia Wastewater and Sweetwater Authority serve most of the county's infill.

The count: 18 cities, 84 special districts, 48 school and college boards, and about 25 joint and state bodies. San Diego alone adds 43 boards, 65 maintenance districts, 18 business districts and 55 recreation groups. Every body was confirmed on a page fetched on 2026-12-21.

Three cities have no planning commission: Poway, Santee and Solana Beach. Their councils decide land use, so watching Council covers it.

## How this was built

- **City lists.** Each city's official boards page or its agenda system, fetched 2026-12-21. Where a city page blocked plain requests, a browser-impersonating fetch got through.
- **Agenda systems as a check.** eScribe meeting types (Chula Vista, National City, Imperial Beach, La Mesa, Coronado). Laserfiche folders (Vista, Poway). Legistar (Oceanside). Municode Meetings (Escondido). CivicPlus AgendaCenter (Del Mar).
- **What is stored.** Bodies counted in the watchdog's `data/<city>/meetings`, not only the config.
- **Districts and schools.** Each of 40 district and authority sites and 48 school and college sites was fetched. The agenda page and platform were read from it.
- **Every special district.** The LAFCO directory of February 2026 names all 84 districts, with meeting times. Each district's site was then fetched for its agenda page.
- **District service areas.** These also come from the LAFCO directory. Where LAFCO does not say which city a district serves, it is marked as inference.

Confidence is **high** for any body named on a page fetched on 2026-12-21. Rows marked **unverified** were not seen on a fetched page.

Two earlier passes by research subagents came back partial, because they had no shell to run the impersonating fetch. Their verified rows are folded in here; their unverified rows were checked again or dropped.

Relevance: **H** decides or shapes housing, land use or transport directly. **M** shapes it indirectly. **L** has no housing role.

## North County coastal

### Oceanside

Source: Oceanside Legistar and the city's boards page.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Housing Commission | yes | H |
| Manufactured Home Fair Practices Commission | yes | M |
| Downtown Advisory Committee | yes | M |
| Historic Preservation Advisory Commission | yes | M |
| Economic Development Commission | yes | M |
| Utilities Commission and its water, sewer, budget and solid waste subcommittees | yes | M |
| Citizen Investment Oversight; Measure X Oversight | yes | L |
| Housing Commission Manufactured Home Parks Ad Hoc Committee | no | M |
| Project Specific Review Committee; Redevelopment Advisory Committee | no | M; listed on Legistar, may be dormant |
| Rehabilitation Loan Review Committee | no | L |
| Relocation Appeals Board | no | L |
| Buena Vista Lagoon Joint Powers Committee | stored via Carlsbad | L |
| Commission on Aging, Community Relations, Youth, Arts, Library, Parks, Police and Fire, Harbor and Beaches | fetched, not sent to the model | L |
| Small Craft Harbor District (Council is the board) | no | L to M |

These districts serve Oceanside:
- Water and sewer are city-run. Rainbow MWD serves the northeast edge (M).
- Schools: Oceanside Unified (M), Vista Unified in the east, MiraCosta College (M).
- Tri-City Healthcare District (L).
- NCTD is headquartered here and is stored.

### Carlsbad

Source: Carlsbad's boards page.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Housing Commission | yes | H |
| Traffic Safety and Mobility Commission | yes | H |
| Historic Preservation Commission | yes | M |
| Growth Management Citizens Committee | yes | H |
| Design Review Committee | yes | M |
| Agricultural Conversion Mitigation Fee Committee | yes | L |
| Environmental Sustainability; Arts; Library; Parks; Senior; Community-Police; Investment Review | yes | L |
| Golf Lodging and Tourism BID boards | yes | L |
| Palomar Airport Advisory Committee | no | M; McClellan-Palomar land and noise |
| City/School Committee | no | L |
| Carlsbad Municipal Water District (Council is the board) | partly (joint sessions) | H |

These districts serve Carlsbad:
- **Water and sewer:** Carlsbad MWD (H), Vallecitos WD (H), Olivenhain MWD (H) and Leucadia Wastewater District (H).
- **Sewage treatment:** Encina Wastewater Authority (H).
- **Schools:** Carlsbad Unified (M). Parts are served by San Marcos Unified, Encinitas Union and San Dieguito Union High.
- **Other:** Clean Energy Alliance (L); Tri-City Healthcare District (L).

### Encinitas

Source: Encinitas boards page; the watchdog stores every body in its Granicus view.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Zoning Administrator hearings | yes | H |
| Mobility and Traffic Safety Commission | yes | H |
| Housing Authority | yes | H |
| San Dieguito Water District (Council is the board) | yes | H |
| Environmental; Public Health and Safety; Business; Arts; Parks; Senior; Youth; Urban Forest Advisory | yes | L to M |
| Encinitas Ranch Golf Authority | yes | L |

These districts serve Encinitas:
- **Water:** San Dieguito WD (stored) and Olivenhain MWD (H).
- **Sewer:** Leucadia Wastewater District (H) and the San Elijo JPA for Cardiff (M). Both feed treatment JPAs.
- **Schools:** Encinitas Union, Cardiff SD and San Dieguito Union High.
- **Power:** San Diego Community Power.

### Solana Beach

Source: the city's citizen commissions page. The city has no planning commission; Council hears projects.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| View Assessment Commission | yes (37 meetings stored) | H |
| Climate and Resiliency Commission | yes | M |
| Budget and Finance; Parks; Public Arts | yes | L |
| Business Liaison and School Relations standing committees | yes | L |

The earlier subagent called View Assessment a gap. It is stored.

These districts serve Solana Beach:
- **Water:** Santa Fe Irrigation District (M) and San Dieguito WD in part.
- **Sewer:** San Elijo JPA (M).
- **Schools:** Solana Beach SD and San Dieguito Union High.
- **Power:** Clean Energy Alliance.

### Del Mar

Source: Del Mar's AgendaCenter, which lists 14 bodies.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Design Review Board | yes | H |
| Citizens' Participation Program (pre-application project meetings) | yes | H |
| Traffic and Parking Advisory Committee | yes | M |
| Administrative Hearings | yes | M |
| Lagoon; Sustainability; Undergrounding; Finance; Parks; Measure Q | yes | L to M |
| Shores Park Master Plan Ad-hoc Advisory Committee | yes (4 meetings) | M |
| 22nd District Agricultural Association (Del Mar Fairgrounds board) | no | H; the city has asked it for a hearing on housing |

These districts serve Del Mar:
- **Schools:** Del Mar Union and San Dieguito Union High.
- **Other:** Clean Energy Alliance; San Dieguito River Park JPA (L to M).

## North County inland

### San Marcos

Source: sanmarcosca.gov boards page and Granicus.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | **no** | H; meets 1st and 3rd Monday; PDFs on the city site |
| Traffic Commission | no | M; meets 1st Wednesday |
| Climate Action Plan committee | no | L to M |
| Mobile Home Rent (review board) | 2 meetings stored | M |
| Budget Review; Measure Q Oversight; Parks and Recreation; Youth; Community Foundation | no | L |
| San Marcos Fire Department (Council is the board, per LAFCO) | no | L to M |

The city's Successor Agency Oversight Board was dissolved in 2018. A countywide board replaced it.

These districts serve San Marcos:
- **Water and sewer:** Vallecitos WD, the main provider (H), and Vista Irrigation District in the west (H).
- **Schools:** San Marcos Unified (M); Palomar College (M).
- **Other:** Palomar Health (L); Encina Wastewater Authority, through Vallecitos (H).

### Vista

Source: the city's Boards and Commissions page at vista.gov, plus its Laserfiche folders. The city moved from cityofvista.com in August 2024.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Traffic Commission | no | M |
| Mobile Home Park Review Board | no | M |
| Homelessness Commission | no | M |
| Community Development Block Grant committee | no | L to M |
| Building Board of Appeals | no | M |
| Downtown Vista Committee; Council Standing Committee on Homelessness | no | M |
| Community Safety; Environmental; Parks; Public Arts; Senior; Youth; Sales Tax Oversight; Investment Advisory | no | L |
| Central Vista BID | no | L |
| Buena Sanitation District (Council is the board) | no | H |

The Laserfiche tree marks the Successor Agency Oversight Board, Community Development Commission and Industrial Development Authority as inactive.

These districts serve Vista:
- **Water:** Vista Irrigation District (H) and Vallecitos WD (H).
- **Sewer:** Buena Sanitation District (H), treated at Encina.
- **Fire:** Vista Fire Protection District for the unincorporated fringe (M).
- **Schools:** Vista Unified (M).
- **Health:** Tri-City Healthcare District (L).

### Escondido

Source: Escondido's Municode Meetings, which lists eight bodies.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Transportation Commission | yes | H |
| Building Advisory and Appeals Board | yes (3) | M |
| Historic Preservation Commission | configured; no stored meetings found | M |
| Council subcommittees: housing, utilities, economic development, budget and others | yes | M |
| Library Board; Public Art Commission | yes | L |

These districts serve Escondido:
- **Water:** city-run, plus Rincon del Diablo MWD for parts (H).
- **Fire:** Deer Springs FPD on the north edge (M).
- **Schools:** Escondido Union, Escondido Union High and Palomar College.
- **Other:** Palomar Health (L); Clean Energy Alliance (L).

### Poway

Source: Poway's boards page, which lists only three committees. Poway has no planning commission.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Traffic Safety Committee | no | M |
| Budget Review Committee; Parks and Recreation Advisory Committee | no | L |

These districts serve Poway:
- Water and sewer are city-run.
- **Schools:** Poway Unified (M).
- **Other:** Palomar Health; Pomerado Cemetery District (L).

## South County

### Chula Vista

Source: chulavistaca.gov boards page and eScribe.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Housing and Homelessness Advisory Commission | no | H |
| Mobilehome Rent Review Commission | no | H; rent control for mobile homes |
| Traffic Safety Commission | no | H |
| Growth Management Oversight Commission | no | M; on eScribe, not on the current official list, may be dissolved |
| Board of Appeals and Advisors | no | M; building code appeals |
| Sustainability Commission | no | M |
| Parks and Recreation Commission | no | L |
| Measure A and Measure P oversight; Charter Review; Ethics; Library; Arts; Civil Service; Human Relations; Health, Wellness and Aging; Police advisory; Privacy; Veterans | no | L |
| South County Higher Education task force; University Center Joint Task Force | no | M; a university site, possibly finished |

These districts serve Chula Vista:
- **Water:** Otay Water District in the east (H) and Sweetwater Authority in the west (H).
- **Schools:** Chula Vista Elementary (M) and Sweetwater Union High (H); Southwestern College (M).
- **Port:** the Bayfront Cultural and Design Committee and the Bayfront Facilities Financing Authority (M).
- **Power:** San Diego Community Power.

### National City

Source: nationalcityca.gov boards page and eScribe.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | **no** | H; on the city site, not on eScribe |
| National City Housing Authority (Council is the board) | no | M |
| Successor Agency to the Redevelopment Agency | no | M; holds former redevelopment land |
| Public Art; Parks, Recreation and Senior; Civil Service; Community and Police Relations | no | L |

These districts serve National City:
- **Water:** Sweetwater Authority (H). Council members sit on its board.
- **Fire:** Lower Sweetwater FPD, served by the city (L).
- **Schools:** National SD (M) and Sweetwater Union High (H).
- **Other:** the Port; San Diego Community Power.

### Imperial Beach

Source: the city's Boards and Committees page, its sitemap and eScribe. Council agendas say Council also sits as four other bodies. They are the Planning Commission, Public Financing Authority, Housing Authority and Successor Agency.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission (Council sits as it) | yes, inside Council meetings | H |
| Housing Authority (Council sits as it) | yes, inside Council meetings | H |
| Public Financing Authority; Successor Agency (Council sits as them) | yes, inside Council meetings | M |
| Design Review Board | **no** | H; reviews projects against the Local Coastal Program; 3rd Thursday, 4 p.m. |
| Tidelands Advisory Committee | no | M |
| Parks and Recreation Committee | no | L |
| Veterans and Military Affairs Committee | no | L |
| Youth Advisory Committee (staff-run, Parks department) | no | L |
| Law Enforcement Ad Hoc Committee; other Council ad hoc committees | no | L |

The city's own Oversight Board stopped meeting in July 2018, when the countywide board took over.

These districts serve Imperial Beach:
- Water comes from California American Water, a private company.
- **Schools:** South Bay Union (M) and Sweetwater Union High (H).
- **Other:** the Port; San Diego Community Power.

### Coronado

Source: Coronado Municipal Code Title 2, eScribe and stored meetings. The code lists seven bodies. They are Auditing, Board of Appeals, Civil Service, Historic Resource, Library, Parks and Recreation, and Planning and Design. The city's page says eight boards plus three seats on partner agencies. Its contact form names the eight. They are Planning, Historic Resource, Civil Service, Cultural Arts, Library, Parks and Recreation, Mobility, and Discover Coronado. The partner seat on the form is Port Commissioner.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning and Design Commission | partly; older Planning Commission and Design Review rows are stored | H; the merged body now hears design review and the coming objective design standards |
| Board of Appeals | no | M; building code appeals |
| Auditing Committee | no | L |
| Coronado Financing Authority (Council is the board) | no | L |
| Successor Agency to the Community Development Agency | inside Council | L |
| Historic Resource Commission | yes | M |
| Mobility Committee | yes (2) | M |
| Traffic Operations Committee | yes (4) | M |
| Street Tree Committee | yes | L |
| Naval Complexes Coordinating Group | yes | M |
| Discover Coronado/CTID (tourism BID) | yes | L |
| Civil Service; Cultural Arts; Library; Parks | yes | L |

The config lists only Council, but these rows are stored. The eScribe fetch takes more than the config says.

These districts serve Coronado: private water (Cal-Am), Coronado Unified (L to M), the Port (H).

## East County

### El Cajon

Source: elcajon.gov commissions page.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Gillespie Field Development Council | no | M; land around the County airport |
| Successor Agency Oversight Board | no | L |
| Public Safety Facility Financing Oversight Committee | no | L |
| Personnel Commission | no | L |
| Mission Trails Regional Park Citizens' Advisory Committee | no | L |
| Heartland Communications and Heartland Fire Training authorities | no; agendas linked from El Cajon's commissions pages | L |

These districts serve El Cajon:
- **Water:** Helix Water District (H), with Padre Dam MWD on the east side (H).
- **Schools:** Cajon Valley Union (M), Grossmont Union High (M), Grossmont-Cuyamaca College (M).
- **Health:** Grossmont Healthcare District (L).

### La Mesa

Source: the city's Boards and Commissions page, which lists 12 bodies, and its Council subcommittees page.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Design Review Board | **no** | H; Council has an ad hoc subcommittee reviewing the board itself |
| Mobility Commission | **no** | H |
| Community Parking Commission | no | H |
| Historic Preservation Commission | no | M |
| Environmental Sustainability Commission | no | M |
| Development Services Council Liaison Subcommittee (standing) | no | H |
| Development Permit Process Improvement Subcommittee (standing) | no | H |
| Future of MacArthur Park Subcommittee (standing) | no | M; a city park site |
| Downtown Village Promotion; Public Art; Animal Welfare; Audit (standing subcommittees) | no | L |
| Civic Center Master Plan (ad hoc) | no | M; city land |
| Climate Action Plan Update (ad hoc) | no | M |
| Review of the Design Review Board (ad hoc) | no | H |
| Other ad hoc subcommittees: career expo, America 250, child-friendly city, emergency preparedness, Council-item policy | no | L |
| Arts and Culture; Community Police Oversight Board; Community Relations and Veterans; Parks and Recreation; Personnel Appeals Board; Youth Advisory | no | L |
| Harry Griffen Regional Park JPA | no | L |
| La Mesa Successor Agency (Council is the board) | inside Council | L |

These districts serve La Mesa:
- **Water:** Helix Water District (H).
- **Schools:** La Mesa-Spring Valley (M) and Grossmont Union High (M).
- **Other:** Grossmont Healthcare District; San Diego Community Power.

### Santee

Source: the city's boards page. Santee has no planning commission.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Manufactured Home Fair Practices Commission | no | M |
| CDC Successor Agency | no | M |
| Highway 52 Coalition | no | M; transport advocacy, its own site |
| Council and Santee School District Conference Committee | no | L |
| Community Oriented Policing; Park and Recreation; Salary Setting | no | L |

These districts serve Santee:
- **Water, sewer and recycled water:** Padre Dam MWD (H).
- **Schools:** Santee SD and Grossmont Union High.

### Lemon Grove

Source: Lemon Grove's events site.

| Body | Stored | Relevance |
|---|---|---|
| City Council | yes | H |
| Planning Commission | yes | H |
| Council and school district joint meetings | yes | L |
| Community Advisory Commission | no | L |
| Lemon Grove Sanitation District (Council is the board) | no | H |
| Lemon Grove Roadway Lighting District (Council is the board) | no | L |

These districts serve Lemon Grove:
- **Water:** Helix Water District (H).
- **Schools:** Lemon Grove SD and Grossmont Union High.

## City of San Diego

Source: the city's full boards list, 43 bodies on five pages, plus the parking district and BID pages.

The watchdog stores Council and its committees, Planning, the Hearing Officer and the Historical Resources Board. It also stores the Housing Commission and the planning groups.

| Body | Stored | Relevance |
|---|---|---|
| Mobility Board | no | H; meets 1st Wednesday; letters on the bike plan and community plans |
| La Jolla Shores Planned District Advisory Board | no | H; reviews projects; 3rd Wednesday |
| Uptown Community Parking District board, with Hillcrest and Bankers Hill subcommittees | no | H |
| Downtown, Mid-City and Pacific Beach parking district boards | no | H |
| Old Town parking committee; Kearny Mesa and San Ysidro parking districts (not yet running) | no | L |
| Board of Building Appeals and Advisors | no | M |
| Independent Rates Oversight Committee | no | M; water and sewer rates and capital |
| Otay Mesa Enhanced Infrastructure Financing District Authority | no | M; mostly adjourned meetings |
| Parks and Recreation Board; Mission Bay Park Committee; Balboa Park Committee | no | M |
| Consolidated Plan Advisory Board | no | M; federal housing money |
| Community Reinvestment Review Advisory Committee | no | M |
| Climate Advisory Board; Resiliency Advisory Board; Community Forest Advisory Board | no | L to M |
| Airports Advisory Committee | no | L to M |
| Metro Wastewater JPA, Metro Commission and Metro TAC | no | M; regional sewer costs |
| 18 business improvement districts, including the Downtown property district | no | L; M for Downtown and North Park |
| Maintenance assessment districts | no | L; notices only, no committee list found |
| Old Town Planned District Design Review Board | no | none; ended by ordinance in Oct 2024 |
| Technical Advisory Ad Hoc Committee (Development Services) | no | H; permit process with industry; met Nov 2026 |
| Wetlands Advisory Board | no | none; last agenda April 2020, cancelled |
| Historical Resources Board subcommittees: design, policy, archaeological | no | M |
| Regional Park Improvement Fund Oversight Committee | no | M |
| Municipal Golf Committee; Senior Affairs Advisory Board | no | L |
| Mission Trails Regional Park Task Force and Citizens' Advisory Committee | no | L |
| Otay Valley Regional Park Policy Committee and Citizens' Advisory Committee (JPA with County and Chula Vista) | no | L to M |
| Open space advisory committees: Black Mountain, Los Peñasquitos, Marian Bear, Open Space Canyons, Tecolote | no | L |
| 55 community recreation groups, listed below | no | L to M; they rank park projects |
| Downtown Property and Business Improvement District (San Diego Downtown Partnership) | no | M; renewed to 2035 |
| Other 25 boards (ethics, police, retirement, arts, library, golf, youth and others) | no | L |

The city's page says 18 districts are active. Its ordinance list names Downtown and splits El Cajon Boulevard into Central and Gateway. The groups below are Adams Avenue, City Heights CDC, College Area EDC, Diamond (Black Chamber), City Center and East Village. The others are El Cajon Boulevard, Gaslamp, Hillcrest, La Jolla, Little Italy, Mission Hills, North Park and Ocean Beach. The last three are Old Town, Pacific Beach CDC and San Ysidro (city-run). The groups are nonprofits under contract. Under Council Policy 900-07, each one posts agendas, approved minutes, bylaws and its annual report online. North Park Main Street also lists standing committees.

The city runs 65 maintenance assessment districts for fiscal 2027. Parks and Recreation manages 55. They include Rancho Bernardo, Mira Mesa, Carmel Valley, Black Mountain Ranch, Torrey Highlands, Civita and Liberty Station. Economic Development manages 10 commercial ones. They are Adams Avenue, Barrio Logan, Central Commercial, City Heights and College Heights. The others are Greater Hillcrest, La Jolla, Little Italy, Newport Avenue and North Park. The city's engineer reports page lists them all. No district has its own city board. The city posts district meetings as public notices on the City Clerk's page, under "Miscellaneous". Budgets go to Council each year. Some districts have a volunteer committee inside the local planning group. Stored planning group minutes show one in Linda Vista, Torrey Hills, Rancho Bernardo and Normal Heights.

The 55 community recreation groups (Council Policy 700-42) are on sandiego.gov/parks-and-recreation/general-info/boards/crg. They range from Adams to Willie Henderson Sports Complex. Several are inactive.

These districts serve San Diego:
- **Schools and colleges:** San Diego Unified (H) and the San Diego Community College District (H). Parts are served by Poway Unified, Sweetwater Union High, Del Mar Union, Solana Beach SD and San Ysidro SD.
- **Universities:** UC San Diego, whose long-range plans go to the UC Regents (M to H). SDSU Mission Valley goes to the CSU Trustees (M to H).
- **Fire:** none. San Diego Fire-Rescue is a city department.

## Every special district in the county

LAFCO's February 2026 directory lists 84 special districts: 62 independent and 22 dependent. Every one is below, with its meeting time from LAFCO and the agenda page fetched on 2026-12-21. Coachella Valley Water District and Metropolitan Water District reach into the county but are run from outside it.

H means the district provides water or sewer to places where homes get built, or decides transit or waterfront land. Those districts set connection fees and capacity, so they shape what infill costs.

### Independent districts (own elected board)

| District | Services | Meets | Agenda source | Rel. |
|---|---|---|---|---|
| Alpine Fire Protection District | Structural Fire Protection, Emergency Medical | Third Tuesday of the Month, 5:00 p.m. | alpinefireca.gov/board-of-directors-826531d | M |
| Bonita-Sunnyside Fire Protection District | Structural Fire Protection, Emergency Medical | Second Tuesday of the Month, 8:00 a.m. | bonitafireca.gov/boardmeetings | M |
| Borrego Water District | District Wide: Groundwater Replenishment, Wat | Second and Fourth Tuesday of the Month, 9:00 a.m. | borregowd.org/meetings-documents | M |
| Canebrake (County) Water District | Water | Second Saturday Every Other Month, 9:00 a.m. | canebrakewater.specialdistrict.org/board-meetings | L |
| Cuyamaca Water District | Potable Water | Fourth Wednesday of the Month, 4:00 p.m. | cuyamacawaterdistrict.org | L |
| Deer Spring Fire Protection District | Structural Fire Protection, BLS-ALS Emergency | Second Wednesday of the Month, 4:00 p.m. | deerspringsfire.org | M |
| Descanso Community Water District | Water | Third Tuesday of the Month; Quarterly, 7:00 p.m. | descansowaterdistrict.myruralwater.com/past-agendas | L |
| Fairbanks Ranch Community Services District | Wastewater Treatment, Streetlight Maintenance | First Monday of the Month, 6:00 p.m. (February, May, Novemb | frcsd.com/agendas | M |
| Fallbrook Regional Health District | Healthcare | Second Wednesday of the Month, 6:00 p.m. | fallbrookhealth.org/our-directors | L |
| Fallbrook Public Utility District | Water, Wastewater, Reclaimed Water, Parks and | Fourth Monday of the Month, 4:00 p.m. | fpud.com/board-members | H |
| Casa de Playa Geologic Hazard Abatement District (GHAD) | Geologic Hazard Mitigation | Meets as Needed | no agenda site; one bluff site | L |
| Grossmont Health Care District | Healthcare | First Tuesday and Third Thursday of the Month, 9:00 a.m. | grossmonthealthcare.org/board-of-directors (Diligent) | L |
| Helix Water District | Water, Park and Recreation | First, Third, and Fourth Wednesday of the Month, 3:30 p.m. | hwd.portal.civicclerk.com (CivicClerk) | H |
| Jacumba Community Services District | Water, Park and Recreation | Fourth Tuesday of the Month, 6:00 p.m. | jacumbawater.com/agendas | L |
| Julian Community Services District | Water | Third Thursday of the Month, 6:00 p.m. | juliancsd.org/about-the-jcsd-board | M |
| Lake Cuyamaca Recreation and Park District | Recreation and Park | Fourth Tuesday of the Month, 10:00 a.m. | lakecuyamaca.org/board-meetings | L |
| Lakeside Fire Protection District | Structural Fire Protection, Emergency Medical | Second and Fourth Tuesday of the Month, 5:30 p.m. | lakesidefire.org/board-of-directors (Granicus) | M |
| Lakeside Water District | Water | First Tuesday of the Month, 5:30 p.m. | lakesidewater.org/board-of-directors | H |
| Leucadia Wastewater District | Recycled Water, Wastewater | Second Wednesday of the Month, 5:00 p.m. | lwwd.org/agendas/board | H |
| Lower Sweetwater Fire Protection District | Structural Fire Protection and Emergency Medi | Monthly, 6:30 p.m. | sites.google.com/site/lsfpdistrict/agendas | M |
| Majestic Pines Community Services District | Water | Third Wednesday of the Month, 7:30 p.m. December: Second We | majesticpinescsd.org/board-of-directors.html | L |
| Metropolitan Water District of Southern California | Water | Second Tuesday of the Month | mwdh2o.com (Granicus, IQM2) | L |
| Mission Resource Conservation District | Agricultural, Water Management, Conservation | Third Monday of Every Other Month, 3:00 p.m. | missionrcd.org/board-of-directors | L |
| Mootamai Municipal Water District | Water Rights, Structural Fire Protection and | Quarterly As Needed | no website; LAFCO lists meetings only | L |
| Morro Hills Community Services District | Road Maintenance | First Monday Quarterly, 5:00 p.m. | morrohillscsd.com | L |
| North County Cemetery District | Cemetery, Internment Services | Third Monday of the Month, 5:30 p.m. | northcountycemeterydistrict.com/governing-board | L |
| North County Fire Protection District | Structural Fire Protection, Emergency Medical | Fourth Tuesday of the Month (Except December), 5:00 p.m. S | ncfireca.gov/board-meetings | M |
| North County Transit District | Pending Municipal Service Review | Third Thursday of the Month, 2:00 p.m. | lfportal.nctd.org/weblink/browse.aspx (Laserfiche) | H |
| Oceanus Geologic Hazard Abatement District (GHAD) | Geologic Hazard Mitigation | Meets as Needed | no agenda site; a seawall for one condo bluff in Pacific Beach | L |
| Olivenhain Municipal Water District | Water, Wastewater, Hydroelectric Generation, | Second or Third Wednesday of the Month, 4:00 p.m. | olivenhain.com/about-us/governing-board/board-meetings | H |
| Otay (Municipal) Water District | Water, Wastewater, Recycled Water | First Wednesday of the Month, 3:30 p.m. | otaywater.gov/board-of-directors (Laserfiche) | H |
| Padre Dam Municipal Water District | Water – Limited, Wastewater – Limited, Recycl | First and Third Wednesday of the Month, 4:00 p.m. | padredam.org/269/Agendas-Minutes | H |
| Palomar Health | Healthcare | Second Monday of the Month, 6:30 p.m. | palomarucsdhealth.org/meetings | L |
| Pauma Municipal Water District | Water Rights, Emergency Medical Services | Meetings are held when necessary per District | no website; LAFCO lists meetings only | L |
| Pauma Valley Community Services District | Wastewater And Collection, Treatment and Stor | Fourth Monday of the Month, 10:00 a.m. | paumavalleycsd.ca.gov/board-meetings | M |
| Pomerado Cemetery District | Cemetery, Interment Services | Fourth Wednesday of the Month, 3:00 p.m. | dearborncemetery.com/board-meetings | L |
| Questhaven Municipal Water District | Water | Semi-annual Meetings | no website; LAFCO lists meetings only | L |
| Rainbow Municipal Water District | Water, Wastewater Collection District-Wide: W | Fourth Tuesday of the Month (January-October), 1:00 p.m. Fi | rainbowmwd.ca.gov/meetings | H |
| Ramona Cemetery District | Cemetery, Internment Services | Second Tuesday of the Month, 12:00 p.m. | ramonacemeterydistrict.com/board-of-trustees | L |
| Ramona Municipal Water District | Water, Recycled Water, Sewer, Park Services | Second Tuesday of the Month, 6:00 p.m. | rmwd.org/board-of-directors (Granicus) | H |
| Rancho Santa Fe Community Services District | Wastewater, Reclaimed Water, Landscape, Maint | Second Monday of the Month, 1:30 p.m. | rsfcsd.com/agendas | M |
| Rancho Santa Fe Fire Protection District | Structural Fire Protection, Emergency Medical | Third Wednesday of the Month, 1:00 p.m. | ranchosantafefire.gov/board-of-directors | M |
| Resource Conservation District of Greater San Diego | Water and Soil, Conservation, Fish and Wildli | Second Tuesday of the Month, 10:00 a.m. | rcdsandiego.org/board-of-directors | L |
| Rincon Del Diablo Municipal Water District | Structural Fire Protection and EMS (ID-E), Wa | Second and Fourth Tuesdays of the Month, 5:00 p.m. | rinconwater.org/governance/board-of-directors (Diligent, eScribe) | H |
| Rincon Ranch Community Services District | Road Maintenance | Quarterly | no website; LAFCO lists meetings only | L |
| San Diego County Water Authority | Water | Fourth Thursday of the Month, 9:00 a.m. | sdcwa.org/about-us/board-of-directors | H |
| San Diego Unified Port District | Pending Municipal Service Review | Second Tuesday of the Month, 1:00 p.m. | portofsandiego.org/about-port-san-diego/board-meetings (eScribe) | H |
| San Luis Rey Municipal Water District | Water Rights, Water Storage Rights of Landown | Third Wednesday of the Month, 4:00 p.m. | sanluisreymwd.specialdistrict.org | L |
| San Miguel Consolidated Fire Protection District | Structural Fire Protection, Emergency Medical | Second Wednesday of the Month, 5:30 p.m. | sanmiguelfire.gov/board-meetings | M |
| Santa Fe Irrigation District | Water | Third Thursday of the Month, 8:30 a.m. | sfidwater.org/AgendaCenter (CivicPlus AgendaCenter) | H |
| South Bay Water District | Water | Second and Fourth Wednesdays of the Month, 5:00 p.m. | sweetwater.org/455/Agendas-Minutes (eScribe) | H |
| Tri-City Medical Center | Healthcare | Fourth Thursday of the Month, 3:30 p.m. | tricitymed.org | L |
| Upper San Luis Rey Resource Conservation District | Soil Conservation, Soil Erosion, Water Conser | Second Thursday of Month, 1:00 p.m. (January, April, Augus | uppersanluisreyrcd.net/board-of-directors | L |
| Vallecitos Water District | Water, Wastewater, Reclaimed Wastewater | First and Third Wednesday of the Month, 5:00 p.m. | vwd.org/departments/board-of-directors (Granicus, Laserfiche) | H |
| Valley Center Cemetery District | Cemetery, Internment Service | Second Tuesday of the Month, 10:00 a.m. | valleycentercemetery.org | L |
| Valley Center Fire Protection District | Structural Fire Protection, ALS Emergency Med | Third Thursday of the Month, 6:00 p.m. | valleycenterfire.com/board-of-directors | M |
| Valley Center Municipal Water District | Water, Wastewater, Recycled Water | First and Third Monday of the Month, 2:00 p.m. | vcmwd.org/Board/Board-of-Directors | H |
| Vista Fire Protection District | Structural Fire Protection, Emergency Medical | Second Wednesday of the Month, 1:00 p.m. | vistafireprotectiondistrict.org/board-of-directors-da8c | M |
| Vista Irrigation District | Potable Water | First and Third Wednesday of the Month, 9:00 a.m. | vidwater.org/board-of-directors-0cd80e4 | H |
| Whispering Palms Community Services District | Wastewater, Roadside Landscape Maintenance, S | Second Tuesday of the Month, 4:00 p.m. | wpcsd.net/agendas | M |
| Wynola Water District | Water | Second Saturday of the Month, 9:00 a.m. | wynolawaterdistrict.com/board-meetings | L |
| Yuima Municipal Water District | Water Service District-wide: Structural and W | Fourth Monday of the Month, 2:00 p.m. | yuimamwd.com/index.php/board-of-directors | L |

### Dependent districts (a city council or the Board of Supervisors is the board)

| District | Services | Meets | Agenda source | Rel. |
|---|---|---|---|---|
| Buena Sanitation District | Wastewater | Second and Fourth Tuesday of the Month, 5:30 p.m. | Vista Council agenda | H |
| Carlsbad Municipal Water District | Water, Wastewater, Reclaimed Water | 3 Tuesdays a Month | Carlsbad Council agenda | H |
| County Service Area No. 17 (San Dieguito Paramedic) | Emergency Medical Service, EMS Ambulance Tran | First Tuesday of the Month (February, May, August, and Novem | Board of Supervisors | L |
| County Service Area No. 26 (Rancho San Diego) | Landscape Maintenance, Open-Space Maintenance | Monthly meetings paused due to failed quorum; contact Mike W | BoS; advisory committee via sdparks.org | L |
| County Service Area No. 81 (Fallbrook Local Parks) | Park Maintenance | Third Thursday of the Month, 9:00 a.m. | BoS; advisory committee via sdparks.org | L |
| County Service Area No. 83 (San Dieguito Local Parks) | Park Maintenance | N/A | BoS; advisory committee via sdparks.org | L |
| County Service Area No. 122 (Otay East Mesa) | Infrastructure Planning | Second and Fourth Tuesday of the Month, 9:00 a.m. Second an | Board of Supervisors (Legistar sdcounty) | H |
| County Service Area No. 128 (San Miguel Local Park) | School Based Recreational Program, Park Maint | First Tuesday of the Month, 6:30 p.m. | BoS; advisory committee via sdparks.org | L |
| County Service Area No. 135 (Regional Communications) | Regional Communications Systems | Third Monday of the Month, 1:00 p.m. | rcs800mhz.org board page (Granicus) | L |
| County Service Area No. 136 (Sundance Detention Basin) | Flood Control Detention Basin | Second and Fourth Tuesday of the Month, 9:00 a.m. Second an | Board of Supervisors (Legistar sdcounty) | L |
| County Service Area No. 137 (Live Oak Springs) | Water Service | Second and Fourth Tuesday of the Month, 9:00 a.m. Second an | Board of Supervisors | L |
| County Service Area No. 138 (Valley Center Parks and Recreation) | Parks and Recreation | Third Monday of the Month, 3:00 p.m. | BoS; advisory committee via sdparks.org | L |
| Lemon Grove Roadway Lighting District | Lighting | First and Third Tuesday of the Month, 6:00 p.m. | Lemon Grove Council agenda | L |
| Lemon Grove (County) Sanitation District | Wastewater Collection | First and Third Tuesday of the Month, 6:00 p.m. | Board of Supervisors (Legistar sdcounty) | H |
| Oceanside Small Craft Harbor District | Public Small Marine-Craft Facility and Relate | Third Monday of the Month, 5:00 p.m. (February, April, June | Oceanside Council agenda | M |
| San Diego County Fire Protection District | Fire Protection and Emergency Medical Service | Annually, set by the Board of Supervisors | Board of Supervisors (Legistar sdcounty) | M |
| San Diego County Flood Control District | Stormwater Management | First Thursday of the Month, 9:30 a.m. | Board of Supervisors (Legistar sdcounty) | M |
| San Diego County Sanitation District | Sewer Service (Wastewater) | Second and Fourth Tuesday of the Month, 9:00 a.m. Second an | Board of Supervisors (Legistar sdcounty) | H |
| San Diego County Street Lighting Maintenance District | Lighting | N/A | Board of Supervisors (Legistar sdcounty) | L |
| San Dieguito (Irrigation) Water District | Potable (Drinking) Water, Recycled Water | Third Wednesday of the Month, 5:00 p.m. | Encinitas Council agenda (stored) | H |
| San Marcos Fire Department | Structural Fire Protection, Emergency Medical | Second and Fourth Tuesday of the Month, 6:00 p.m. | San Marcos Council agenda | M |
| Coachella Valley Water District | Domestic Water (Riverside/Imperial), Sanitati | First and Second Tuesday of the Month, 8:00 a.m. | cvwd.org/151/Board-Agendas (PrimeGov) | M |

Rancho Santa Fe CSD's site shows a captcha to scripts, but loads in a real browser. San Luis Rey MWD, Cuyamaca WD, Morro Hills CSD and Valley Center Cemetery loaded, but no agenda page was found.

## Joint powers authorities and other boards

LAFCO does not oversee these. Each was checked on its own site.

| Body | Members | Agenda source | Rel. |
|---|---|---|---|
| Sweetwater Authority | Chula Vista area (South Bay Water District) and National City | sweetwater.org/455/Agendas-Minutes (eScribe) | H |
| Encina Wastewater Authority | Carlsbad, Vista, Buena SD, Vallecitos, Leucadia, Encinitas | encinajpa.com/about/board-of-directors | H |
| San Elijo Joint Powers Authority | Encinitas and Solana Beach | sejpa.org/about-us/board-of-directors (Diligent) | M |
| Metro Wastewater JPA, Metro TAC, Finance Committee | 12 agencies on San Diego's sewer system | metrojpa.org/board-meetings | M |
| San Diego Housing Commission | City of San Diego | sdhc.org board meetings page (Granicus) | H; stored |
| Housing Authority of the County of San Diego | Board of Supervisors | Legistar sdcounty | H; Legistar body |
| Oceanside, Carlsbad, National City, Encinitas, Imperial Beach housing authorities | Each Council | Council agendas | H |
| Regional Task Force on Homelessness | Regional board | rtfhsd.org board page | M |
| Countywide Redevelopment Successor Agency Oversight Board | County-run since July 2018 | Board of Supervisors site | M; disposes of former redevelopment land |
| San Diego Community Power | Nine member cities and the County | sdcommunitypower.org/meetings-agendas (Granicus) | L |
| Clean Energy Alliance | Carlsbad, Del Mar, Solana Beach, Escondido, San Marcos, Vista | thecleanenergyalliance.org/board | L |
| San Dieguito River Park JPA | County and five cities | sdrp.org/jpa-board | L to M |
| Mission Trails Regional Park Task Force | City of San Diego and Santee | sandiego.gov open space advisory page | L |
| Otay Valley Regional Park Policy Committee | San Diego, Chula Vista, County | sandiego.gov open space advisory page | L |
| Buena Vista Lagoon Joint Powers Committee | Carlsbad and Oceanside | Carlsbad agendas; its own site returned 500 | L |
| Chula Vista Bayfront Facilities Financing Authority | Port and Chula Vista | Port eScribe | M |
| Heartland Fire Training Authority; Heartland Communications Facility Authority | Coronado, El Cajon, La Mesa, Lemon Grove, Santee, four fire districts and Viejas | elcajon.gov commissions pages; no site of its own | L |
| North County Dispatch JPA | North County fire agencies, Carlsbad among them | ncdjpa.org; archive on ncdjpa.granicus.com | L |
| San Diego Regional Airport Authority, sitting as Airport Land Use Commission | Regional | san.org/meetings-and-agendas | H; ALUC can cap density near airports |
| San Diego Tourism Marketing District | Hotel assessment district | sdtmd.org/board-members | L |
| San Diego River Conservancy (state) | State | sdrc.ca.gov/meetings | L |
| Regional Water Quality Control Board, San Diego Region (state) | State | waterboards.ca.gov calendar | M |
| California Coastal Commission (state; coastal zone) | State | coastal.ca.gov/meetings/agenda | H; stored as "coastal" |
| San Diego Air Pollution Control District | County | sdapcd.org | L |
| 22nd District Agricultural Association (state) | State | sdfair.com | H for Del Mar |

## School and college boards: where their agendas live

School districts can build workforce housing on their own land (AB 2295, 2023). They also sell surplus land through a set public process. The largest landholders matter most: San Diego Unified, Sweetwater Union High, the San Diego Community College District and Poway Unified.

| Body | Agenda page | Platform |
|---|---|---|
| San Diego Unified | sandiegounified.org/about/board_of_education | site PDFs |
| Sweetwater Union High | youtube.com/user/suhsdk12 | Simbli |
| Chula Vista Elementary | cvesd.org/district/board-of-education | BoardDocs |
| Poway Unified | powayusd.com/apps/pages/index.jsp | Simbli |
| Grossmont Union High | guhsd.community.diligentoneplatform.com/Portal/ | Diligent |
| Oceanside Unified | oside.us/our-district/board-of-education | BoardDocs |
| Vista Unified | vistausd.org/board-of-education | Simbli |
| San Marcos Unified | smusd.org/governing-board-meetings | site; also BoardDocs, Simbli |
| Escondido Union | eusd.community.highbond.com/Portal/ | Diligent |
| Escondido Union High | euhsd.org/apps/pages/index.jsp | Diligent |
| Carlsbad Unified | carlsbadusd.net/agendas-minutes | BoardDocs |
| Encinitas Union | go.boarddocs.com/ca/eusd/Board.nsf/Public | BoardDocs |
| San Dieguito Union High | sduhsd.net/__catapult_pages/4bf5cf93-5d78-4a5b-aefe-504b46ca | site; also BoardDocs, Simbli |
| Cajon Valley Union | simbli.eboardsolutions.com/index.aspx | Simbli |
| La Mesa-Spring Valley | lmsvschools.org/board | Simbli |
| Lemon Grove SD | lemongrovesd.net/apps/pages/index.jsp | Diligent |
| National SD | board page, link is script | Simbli |
| South Bay Union | sbusd.org/apps/pages/index.jsp | Diligent |
| San Ysidro SD | sysd.us | site PDFs |
| Santee SD | santeesd.net/district/department/business_services/facilitie | site PDFs |
| Coronado Unified | coronadousd.granicus.com/ViewPublisher.php | Granicus |
| Del Mar Union | board page, link is script | BoardDocs |
| Solana Beach SD | sbsd.k12.ca.us/board-of-education/board-of-education | site; also BoardDocs, Simbli |
| Cardiff SD | cardiffschools.com/our-district/school-board/agendas-minutes | Simbli |
| Rancho Santa Fe SD | rsfschool.net/school-board/board-agendas-and-minutes | site PDFs |
| Ramona Unified | ramonausd.net | site PDFs |
| Fallbrook Union Elementary | simbli.eboardsolutions.com/SB_Meetings/SB_MeetingListing.asp | Simbli |
| Fallbrook Union High | fuhsd.net/district/board-of-trustees | Simbli |
| Bonsall Unified | simbli.eboardsolutions.com/Index.aspx | Simbli |
| Valley Center-Pauma Unified | vcpusd.org | Simbli |
| Alpine Union | alpineschools.net/page/board-meeting-agendas-and-minutes | site PDFs |
| Lakeside Union | lakesideusd.org/board-of-trustees | site PDFs |
| Jamul-Dulzura Union | jdusd.net/page/board-of-education | Simbli |
| Dehesa SD | docs.google.com/document/d/17fYo7NKCHU5fhG_jFqCv-jmIjM9uKw7q | site PDFs |
| Mountain Empire Unified | meusd.org/Departments/Board/Agendas-Board-Packets--Minutes/i | site; also BoardDocs, Simbli |
| Julian Union Elementary | drive.google.com/drive/folders/1Y93P11rRD4KociEi6fg4qm3VDneg | site PDFs |
| Julian Union High | juhsd.org/page/board-of-education | Simbli |
| Borrego Springs Unified | bsusd.net/what_s_new/board_meeting_3-12-2025 | IQM2 |
| Spencer Valley SD | svesd.net/board-of-trustees/meetings-agendas | PDFs; 2nd Wednesday, 5 p.m. |
| Vallecitos SD | vesd.net/board-of-trustees | Simbli |
| Warner Unified | 5il.co/1s6bf | Simbli |
| San Pasqual Union | sanpasqualunion.net/school-site-council/2026-2027-agendas | site PDFs |
| SDCOE | sdcoe.net/board-of-education | Simbli |
| San Diego CCD | sdccd-edu.community.diligentoneplatform.com/portal/ | Diligent |
| Grossmont-Cuyamaca CCD | gcccd.edu/_resources/docs/governing-board/pdf/Board%20Schedu | Simbli |
| MiraCosta CCD | miracosta.edu/office-of-the-president/board-of-trustees/inde | site PDFs |
| Palomar CCD | palomar.community.diligentoneplatform.com/Portal/MeetingType | Diligent |
| Southwestern CCD | swccd.diligent.community/Portal/MeetingInformation.aspx | Diligent |

Whether each district runs a housing or surplus-land program was not checked.

## Above the cities

These bodies span many cities. They are listed for completeness.

| Body | What it decides | Relevance |
|---|---|---|
| MTS Board and Executive Committee | Housing on MTS land at trolley stations | H |
| Board of Port Commissioners | Waterfront land in five bay cities | H |
| Airport Land Use Commission (Airport Authority board) | Can cap density near airports | H |
| SANDAG Executive Committee and working groups | Board agenda; regional plan inputs | M |
| SDCWA Board | Wholesale water and supply plans | M |
| LAFCO | Annexations and spheres of influence | M |
| County Planning Commission, Sanitation and Fire districts | Unincorporated areas only | H for those areas |

## Contradictions resolved

- **Solana Beach View Assessment.** The subagent called it a gap. The watchdog stores 37 of its meetings.
- **Coronado.** The config lists Council only, yet nine other bodies are stored.
- **Old Town design board.** It is still on San Diego's list, but an October 2024 ordinance ended it.
- **Successor agency oversight boards.** Those in San Marcos, La Mesa and Vista were dissolved in 2018. A countywide board replaced them.
- **Chula Vista Growth Management Oversight Commission.** It is on eScribe but missing from the official list. It may be gone.

## Gaps

- **Heartland Communications:** it has no agenda site of its own. El Cajon's pages list its members, but not a meeting schedule.
- **Maintenance district committees:** these were found in four places only, through stored planning group minutes. Others may exist inside other planning groups.
- **Platforms.** The platform column is read from links on each site. A district can use more than one.
- **Relevance ranks** are judgment from each body's powers.

## Sources

- **City boards pages,** 2026-12-21:
  - Oceanside, Carlsbad, Encinitas, Solana Beach, San Marcos, Poway, Chula Vista.
  - National City, El Cajon, Santee and San Diego (all five list pages).
- **City agenda systems,** 2026-12-21:
  - eScribe: Chula Vista, National City, Imperial Beach, La Mesa, Coronado.
  - Laserfiche: Vista and Poway.
  - Others: Oceanside Legistar, Escondido Municode Meetings, Del Mar AgendaCenter, Lemon Grove events.
- **The 40 district and authority sites and 48 school and college sites** in the tables above.
- **LAFCO Local Agencies Directory,** February 2, 2026, item 5k. All 84 districts, with meeting times.
- **Coronado Municipal Code** Title 2, coronado.municipal.codes.
- **Imperial Beach Council agendas** stored by the watchdog, for the bodies Council sits as.
- **San Diego Parks pages** for maintenance districts, recreation groups and open space committees.
- **San Diego parking district and BID pages:** sandiego.gov/parking/districts and /economic-development/resources/bidorgs.
- **The watchdog's own `data/*/meetings`,** 2026-12-21.
