# proyecto-cambalache-argentina-songs

## About

**Proyecto Cambalache - Argentina songs** is an open, rights-respecting direct-link archive for **Argentinian songs** across rhythm games (`GH:WoR`, `RB3`, `GHWTDE`, `Clone Hero / YARG`), paired with an automated multi-source discovery and redirect-verification pipeline.

> [!IMPORTANT]
> **Direct Links & Proper Attribution Only:** No copyrighted audio, stems, or compiled chart archives are hosted in this repository. Each indexed entry links directly to its original release page or download host and credits the original artists and community charters.

## Features

- **Multi-Source Discovery (`scripts/cambalache_scraper.py`):** Queries **RhythmVerse**, **CCDG / Enchor**, and **Reddit** (`r/CloneHero`, `r/RockBand`, `r/GHWTDE`, `r/yarg`) for Argentinian custom songs.
- **Per-Song Markdown Entries:** Automatically creates `songs/<Artist> - <Song>.md` with the download/release link, target game formats, source platform, and charter credit.
- **Redirect & Link Analysis:** Follows HTTP redirects (`HEAD` with `GET` fallback), records the redirect chain, HTTP status, and final resolved URL, and checks whether the target resolves to a valid song/download page.
- **Automated Git Commits:** Optionally stages, commits (`--commit`), and pushes (`--push`) verified entries and `catalog/index.json` updates straight to GitHub.

## How to Use

### Run the Scraper & Redirect Analyzer

```bash
# Search across RhythmVerse, CCDG, and Reddit (dry-run preview)
python scripts/cambalache_scraper.py --query "Patricio Rey" --sources rhythmverse ccdg reddit --dry-run

# Save <Artist> - <Song>.md files, analyze redirects, and commit to GitHub
python scripts/cambalache_scraper.py --query "Charly Garcia" --sources rhythmverse ccdg reddit --commit

# Target another local archive repo (e.g. proyecto-tarea-fina)
python scripts/cambalache_scraper.py --query "Patricio Rey" --target-dir ../proyecto-tarea-fina --commit
```

### Run Unit Tests

```bash
python -m unittest discover -s tests -v
```
