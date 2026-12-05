# Editing the Tracery grammars

The bot reads the entry file in [bots.json](../bots.json), then loads its
`corpora_files` in order. These files use JSON5. A rule can refer to a rule in
any included file with `#rule_name#`. File paths are relative to the configured
grammar directory. For new rules, define each name once and keep repeated
choices in a rule's array when they are meant to weight the draw.

## Starfleet Jobs

[starfleetjobs.json](starfleetjobs.json) holds the headline mix and the
dispatch rules for regular vacancies. The four occurrences of
`#vacancy_regular#` give that choice four of the nine places in the headline
draw. The rest of the rules live under [starfleet-jobs/](starfleet-jobs/).

| To edit | File |
| --- | --- |
| Priority transmissions, regular vacancy openings, application instructions, or general hashtags | [postings.json](starfleet-jobs/postings.json) |
| Sports recruitment, temporal recruitment, poet vacancies, or multiple openings | [special-postings.json](starfleet-jobs/special-postings.json) |
| Engineering and user research jobs, employers, or spotlight postings | [engineering-and-research.json](starfleet-jobs/engineering-and-research.json) |
| Devices, ship systems, or technology details | [equipment.json](starfleet-jobs/equipment.json) |
| Counseling posts, specialties, or qualifications | [counseling.json](starfleet-jobs/counseling.json) |
| Arts roles, employers, events, or qualifications | [arts-and-events.json](starfleet-jobs/arts-and-events.json) |
| Reasons for a vacancy, including leave, injuries, or major incidents | [vacancy-reasons.json](starfleet-jobs/vacancy-reasons.json) |
| Ships, shipyards, and duty station wording | [duty-stations.json](starfleet-jobs/duty-stations.json) |
| Sectors, astronomical objects, and survey locations | [sectors-and-surveys.json](starfleet-jobs/sectors-and-surveys.json) |
| Ranks, species, or types of lifeform | [personnel.json](starfleet-jobs/personnel.json) |
| Application codes, phonetic alphabets, or experience counts | [application-codes.json](starfleet-jobs/application-codes.json) |
| The original examples and older response rules | [legacy.json](starfleet-jobs/legacy.json) |

## Star Trek: Grand Designs

[startrek-granddesigns.json](startrek-gd/startrek-granddesigns.json) holds
the episode templates, cast and location bindings, and thread breaks.
[construction.json](startrek-gd/construction.json) holds building descriptions
and components, and [setbacks.json](startrek-gd/setbacks.json) holds the
shortages, labor problems, and other complications during the build.

The existing `corpora_*.json` files load in their original order after these
two includes. Grand Designs keeps its existing overrides for `number` and
`rural_or_urban`. The later values come from
[corpora_numbers.json](startrek-gd/corpora_numbers.json) and
[corpora_startrek_places.json](startrek-gd/corpora_startrek_places.json),
respectively.

Preview either bot from the repository root with
`uv run --locked python bot.py preview starfleet-jobs` or
`uv run --locked python bot.py preview grand-designs`.

## Corpus sources

Darius Kazemi's Corpora is a CC0 collection of JSON word lists and a
historical source for these bots. [Corpora license](https://github.com/dariusk/corpora#license)

Grand Designs adapts the architecture lists in `construction.json`. Its
`rooms` rule shares 96 of 98 entries in order with the upstream list, and
`passages` shares 27 of 28. The local lists include `computer laboratory`
and `Jeffries tube`. [Local rules](startrek-gd/construction.json)
· [Upstream rooms](https://github.com/dariusk/corpora/blob/1109305242d08d851a50f929792a0e7caa7a655b/data/architecture/rooms.json)
· [Upstream passages](https://github.com/dariusk/corpora/blob/1109305242d08d851a50f929792a0e7caa7a655b/data/architecture/passages.json)
