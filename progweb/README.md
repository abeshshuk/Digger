# progweb: a web of DJs in the early-90s prog/Balearic sound

Pulls sets and tracklists from MixesDB (wiki API), NTS (episode JSON), Mixcloud (API), RA podcast pages and YouTube (Data API: descriptions and comments). Lines are parsed and normalised, then deduped into SQLite. DJs are ranked by how many records they share with your seeds, and the web keeps growing as new names turn up.

It uses only the Python standard library, so no installs are needed.

## Run

    cd <folder containing progweb/>
    export YT_API_KEY=...            # optional; without it YouTube is skipped
    python3 -m progweb run --db progweb.db --out .
    python3 -m progweb rank          # re-rank from the DB without fetching
    python3 -m progweb export        # web_tracks.csv for the Discogs player

Responses are cached in the DB for 30 days, so you can stop a run and start it again.

## How the snowball works

1. Scrape every seed from all sources (round 0).
2. Take the records shared most across the web and search MixesDB for other mixes that contain them. The DJs on those mixes become "found".
3. Rank the found DJs. Score = shared records × seed weight × rarity (IDF) × affinity × (1 − anti-overlap)².
   - Affinity is the share of a DJ's records that are also in the web.
   - Anti-overlap is the share of their records that the `anti_seeds` (Guy J, Cattaneo, Khen, melodic techno) also play.
4. A found DJ is promoted to a seed for the next round when they overlap with at least 3 original seeds, affinity is at least 0.12 and anti-overlap is at most 0.1. Promoted DJs count half as much per round (`decay`).
5. Repeat for `rounds`, then write `web.json` and `web_djs.csv`, plus a producers list (artists the web plays most).

All thresholds are in `config.json`.

## Tables

`djs` (role: seed / expanded / found / anti, with generation), `mixes`, `mix_djs`, `tracks` (track_key = exact version, work_key = any version of the record), `mix_tracks`, `http_cache`.
