"""Multi-source custom song scraper, redirect analyzer, and Git committer."""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = "ProyectoCambalache/1.0 (+https://github.com/HipolitoB/proyecto-cambalache-argentina-songs)"
RHYTHMVERSE_SEARCH_URL = "https://rhythmverse.co/songfiles/browse?search={query}"
ENCHOR_SEARCH_URL = "https://api.enchor.us/search"
REDDIT_SEARCH_URL = "https://www.reddit.com/r/{subreddit}/search.json?q={query}&restrict_sr=1&sort=relevance&limit={limit}"
DEFAULT_SUBREDDITS = ("CloneHero", "RockBand", "GHWTDE", "yarg")

INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
URL_RE = re.compile(r"https?://[^\s)\]>\"'`]+")
SONG_HOST_HINTS = (
    "rhythmverse.co",
    "enchor.us",
    "chorus.fightthe.pw",
    "drive.google.com",
    "mega.nz",
    "mediafire.com",
    "dropbox.com",
    "github.com",
    "archive.org",
    "customscreators.com",
)
BLOCKED_PATH_HINTS = ("/login", "/signin", "/404", "accounts.google.com")


@dataclass
class SongResult:
    """Normalized custom song discovery entry."""

    artist: str
    song: str
    download_url: str
    source: str
    formats: str = "Clone Hero / YARG"
    charter: str = "Community Charter (see source link)"
    source_page_url: str = ""
    notes: str = ""


@dataclass
class RedirectAnalysis:
    """HTTP redirect trace and validity assessment for a song link."""

    original_url: str
    final_url: str
    status_code: int
    redirects_to_song: bool
    hops: list[str] = field(default_factory=list)
    content_type: str = ""
    reason: str = ""


class _RedirectTracker(urllib.request.HTTPRedirectHandler):
    """Capture every redirect hop encountered by urllib."""

    def __init__(self) -> None:
        super().__init__()
        self.hops: list[str] = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        resolved = urllib.parse.urljoin(req.full_url, newurl)
        self.hops.append(f"{code} -> {resolved}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def sanitize_filename(artist: str, song: str) -> str:
    """Return a filesystem-safe '<Artist> - <Song>.md' filename."""
    clean_artist = INVALID_FILENAME_CHARS_RE.sub("", artist).strip().strip(".")
    clean_song = INVALID_FILENAME_CHARS_RE.sub("", song).strip().strip(".")
    clean_artist = re.sub(r"\s+", " ", clean_artist) or "Unknown Artist"
    clean_song = re.sub(r"\s+", " ", clean_song) or "Unknown Song"
    return f"{clean_artist} - {clean_song}.md"


def http_get_text(url: str, timeout: int = 15, extra_headers: dict[str, str] | None = None) -> str:
    """Fetch UTF-8 response text with a descriptive User-Agent."""
    headers = {"User-Agent": USER_AGENT}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def http_post_json(url: str, payload: dict, timeout: int = 15) -> dict:
    """Send a JSON POST request and decode the JSON response."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"User-Agent": USER_AGENT, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _split_artist_song(title: str, fallback_artist: str) -> tuple[str, str]:
    cleaned = html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
    for sep in (" - ", " – ", " — "):
        if sep in cleaned:
            left, right = cleaned.split(sep, 1)
            return left.strip(), right.strip()
    return fallback_artist.strip() or "Unknown Artist", cleaned or "Unknown Song"


def parse_rhythmverse_html(raw_html: str, default_artist: str = "") -> list[SongResult]:
    """Extract RhythmVerse songfile links from browse/search HTML."""
    results: list[SongResult] = []
    seen_urls: set[str] = set()
    link_re = re.compile(
        r'<a[^>]+href=["\'](https?://rhythmverse\.co/songfile/[^"\']+|/songfile/[^"\']+)["\'][^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL,
    )
    for href, inner in link_re.findall(raw_html):
        full_url = urllib.parse.urljoin("https://rhythmverse.co", href)
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)
        artist, song = _split_artist_song(inner, default_artist)
        results.append(
            SongResult(
                artist=artist,
                song=song,
                download_url=full_url,
                source="RhythmVerse",
                formats="GH:WoR / RB3 / GHWTDE / Clone Hero",
                source_page_url=full_url,
            )
        )
    return results


def search_rhythmverse(query: str, limit: int = 10) -> list[SongResult]:
    """Query RhythmVerse search page and parse matching song entries."""
    url = RHYTHMVERSE_SEARCH_URL.format(query=urllib.parse.quote_plus(query))
    raw_html = http_get_text(url)
    return parse_rhythmverse_html(raw_html, default_artist=query)[:limit]


def parse_ccdg_payload(payload: dict | str, base_url: str = "https://enchor.us") -> list[SongResult]:
    """Parse CCDG / Enchor JSON or HTML payload into SongResult entries."""
    results: list[SongResult] = []
    if isinstance(payload, dict):
        items = payload.get("data") or payload.get("songs") or payload.get("results") or []
        for item in items:
            if not isinstance(item, dict):
                continue
            artist = str(item.get("artist") or "Unknown Artist").strip()
            song = str(item.get("name") or item.get("song") or item.get("title") or "Unknown Song").strip()
            charter = str(item.get("charter") or "Community Charter").strip()
            md5 = str(item.get("md5") or "").strip()
            direct_url = str(item.get("download_url") or item.get("url") or "").strip()
            if not direct_url and md5:
                direct_url = f"https://www.enchor.us/chart/{md5}"
            if not direct_url:
                continue
            results.append(
                SongResult(
                    artist=artist,
                    song=song,
                    download_url=direct_url,
                    source="CCDG / Enchor",
                    formats=str(item.get("formats") or "Clone Hero / YARG"),
                    charter=charter,
                    source_page_url=direct_url,
                )
            )
        return results

    link_re = re.compile(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
    for href, inner in link_re.findall(payload):
        if not any(tok in href.lower() for tok in ("song", "chart", "download", "drive.google", "mega.nz", "mediafire")):
            continue
        full_url = urllib.parse.urljoin(base_url, href)
        artist, song = _split_artist_song(inner, "Unknown Artist")
        results.append(
            SongResult(
                artist=artist,
                song=song,
                download_url=full_url,
                source="CCDG",
                formats="Clone Hero / YARG / RB3 / GHWTDE",
                source_page_url=full_url,
            )
        )
    return results


def search_ccdg(query: str, ccdg_url: str | None = None, limit: int = 10) -> list[SongResult]:
    """Query CCDG (custom URL) or Enchor API for matching custom songs."""
    if ccdg_url:
        target = ccdg_url.format(query=urllib.parse.quote_plus(query)) if "{query}" in ccdg_url else ccdg_url
        raw = http_get_text(target)
        try:
            parsed: dict | str = json.loads(raw)
        except json.JSONDecodeError:
            parsed = raw
        return parse_ccdg_payload(parsed, base_url=target)[:limit]

    payload = http_post_json(ENCHOR_SEARCH_URL, {"search": query, "page": 1})
    return parse_ccdg_payload(payload)[:limit]


def parse_reddit_listing(payload: dict, default_artist: str = "") -> list[SongResult]:
    """Extract custom song posts and direct download links from Reddit JSON search."""
    results: list[SongResult] = []
    children = ((payload.get("data") or {}).get("children")) or []
    for child in children:
        post = (child or {}).get("data") or {}
        title = str(post.get("title") or "").strip()
        if not title:
            continue
        selftext = str(post.get("selftext") or "")
        permalink = f"https://www.reddit.com{post.get('permalink', '')}" if post.get("permalink") else ""
        post_url = str(post.get("url_overridden_by_dest") or post.get("url") or permalink)

        candidate_urls = URL_RE.findall(selftext) + ([post_url] if post_url else [])
        download_url = permalink
        for url in candidate_urls:
            lowered = url.lower()
            if any(host in lowered for host in SONG_HOST_HINTS) and "reddit.com" not in lowered:
                download_url = url.rstrip(".,;")
                break

        if not download_url:
            continue

        artist, song = _split_artist_song(title, default_artist)
        author = str(post.get("author") or "Reddit User")
        subreddit = str(post.get("subreddit") or "CloneHero")
        results.append(
            SongResult(
                artist=artist,
                song=song,
                download_url=download_url,
                source=f"Reddit (r/{subreddit})",
                formats="Clone Hero / YARG / RB3 / GHWTDE",
                charter=f"u/{author}",
                source_page_url=permalink or download_url,
            )
        )
    return results


def search_reddit(query: str, subreddits: tuple[str, ...] = DEFAULT_SUBREDDITS, limit: int = 10) -> list[SongResult]:
    """Search rhythm-game subreddits via public JSON endpoints."""
    collected: list[SongResult] = []
    per_sub = max(1, min(limit, 10))
    for sub in subreddits:
        url = REDDIT_SEARCH_URL.format(
            subreddit=urllib.parse.quote(sub),
            query=urllib.parse.quote_plus(query),
            limit=per_sub,
        )
        try:
            payload = json.loads(http_get_text(url))
        except Exception:
            continue
        collected.extend(parse_reddit_listing(payload, default_artist=query))
        if len(collected) >= limit:
            break
    return collected[:limit]


def _looks_like_song_destination(final_url: str, status_code: int, content_type: str) -> tuple[bool, str]:
    if not (200 <= status_code < 400):
        return False, f"Non-success HTTP status {status_code}"
    lowered = final_url.lower()
    if any(hint in lowered for hint in BLOCKED_PATH_HINTS):
        return False, "Redirected to login or error page"
    if any(host in lowered for host in SONG_HOST_HINTS):
        return True, "Resolved to recognized rhythm-game/download host"
    if any(ct in content_type.lower() for ct in ("application/zip", "application/octet-stream", "text/html")):
        return True, f"Resolved cleanly ({content_type or 'HTTP 200'})"
    return False, f"Unverified destination ({content_type or 'unknown'})"


def analyze_link_redirect(url: str, timeout: int = 12, opener: urllib.request.OpenerDirector | None = None) -> RedirectAnalysis:
    """Follow HTTP redirects and determine if the URL resolves to a valid song link."""
    tracker = _RedirectTracker()
    active_opener = opener or urllib.request.build_opener(tracker)

    for method in ("HEAD", "GET"):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT}, method=method)
        try:
            with active_opener.open(req, timeout=timeout) as resp:
                final_url = resp.geturl()
                status_code = int(getattr(resp, "status", 200))
                content_type = str(resp.headers.get("Content-Type", ""))
                ok, reason = _looks_like_song_destination(final_url, status_code, content_type)
                return RedirectAnalysis(
                    original_url=url,
                    final_url=final_url,
                    status_code=status_code,
                    redirects_to_song=ok,
                    hops=list(tracker.hops),
                    content_type=content_type,
                    reason=reason,
                )
        except urllib.error.HTTPError as exc:
            if method == "HEAD" and exc.code in (403, 405):
                continue
            return RedirectAnalysis(
                original_url=url,
                final_url=exc.geturl() or url,
                status_code=int(exc.code),
                redirects_to_song=False,
                hops=list(tracker.hops),
                reason=f"HTTP error {exc.code}",
            )
        except Exception as exc:
            return RedirectAnalysis(
                original_url=url,
                final_url=url,
                status_code=0,
                redirects_to_song=False,
                hops=list(tracker.hops),
                reason=f"Request failed: {exc}",
            )

    return RedirectAnalysis(
        original_url=url,
        final_url=url,
        status_code=0,
        redirects_to_song=False,
        hops=list(tracker.hops),
        reason="Unable to resolve URL",
    )


def render_song_markdown(song: SongResult, analysis: RedirectAnalysis) -> str:
    """Render a '<Artist> - <Song>.md' entry with attribution and redirect analysis."""
    hops_text = "; ".join(analysis.hops) if analysis.hops else "Direct (0 redirects)"
    verified_label = "Yes" if analysis.redirects_to_song else "No"
    checked_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        f"# {song.artist} - {song.song}",
        "",
        f"- **Artist:** {song.artist}",
        f"- **Song:** {song.song}",
        f"- **Formats:** {song.formats}",
        f"- **Source:** {song.source}",
        f"- **Charter / Author Credit:** {song.charter}",
        f"- **Direct Link:** {song.download_url}",
    ]
    if song.source_page_url and song.source_page_url != song.download_url:
        lines.append(f"- **Source Post / Page:** {song.source_page_url}")
    lines.extend(
        [
            "",
            "## Redirect Analysis",
            f"- **Original URL:** {analysis.original_url}",
            f"- **Final Resolved URL:** {analysis.final_url}",
            f"- **HTTP Status:** {analysis.status_code}",
            f"- **Redirect Hops:** {hops_text}",
            f"- **Redirects to Song Link:** {verified_label} ({analysis.reason})",
            f"- **Checked At (UTC):** {checked_at}",
        ]
    )
    return "\n".join(lines) + "\n"


def save_song_entries(
    pairs: list[tuple[SongResult, RedirectAnalysis]],
    target_dir: Path,
) -> list[Path]:
    """Write '<Artist> - <Song>.md' files and deduplicate into catalog/index.json."""
    songs_dir = target_dir / "songs"
    catalog_dir = target_dir / "catalog"
    songs_dir.mkdir(parents=True, exist_ok=True)
    catalog_dir.mkdir(parents=True, exist_ok=True)

    catalog_path = catalog_dir / "index.json"
    if catalog_path.exists():
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    else:
        catalog = {"songs": []}
    existing_rows = list(catalog.get("songs", []))
    seen_keys = {
        (row.get("artist", "").lower(), row.get("song", "").lower(), row.get("download_url", ""))
        for row in existing_rows
        if isinstance(row, dict)
    }

    written: list[Path] = []
    for song, analysis in pairs:
        filename = sanitize_filename(song.artist, song.song)
        md_path = songs_dir / filename
        md_path.write_text(render_song_markdown(song, analysis), encoding="utf-8")
        written.append(md_path)

        key = (song.artist.lower(), song.song.lower(), song.download_url)
        if key not in seen_keys:
            seen_keys.add(key)
            entry = asdict(song)
            entry["file"] = f"songs/{filename}"
            entry["redirect_analysis"] = asdict(analysis)
            existing_rows.append(entry)

    catalog["songs"] = existing_rows
    catalog_path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    written.append(catalog_path)
    return written


def commit_and_push(target_dir: Path, paths: list[Path], message: str, push: bool = False) -> bool:
    """Stage created/updated files, commit if changes exist, and optionally push."""
    rel_paths = [str(p.relative_to(target_dir)) for p in paths]
    subprocess.run(["git", "-C", str(target_dir), "add", *rel_paths], check=True)
    diff_check = subprocess.run(["git", "-C", str(target_dir), "diff", "--cached", "--quiet"])
    if diff_check.returncode == 0:
        return False
    subprocess.run(["git", "-C", str(target_dir), "commit", "-m", message], check=True)
    if push:
        subprocess.run(["git", "-C", str(target_dir), "push", "origin", "main"], check=True)
    return True


def collect_songs(
    query: str,
    sources: list[str],
    limit: int = 10,
    ccdg_url: str | None = None,
) -> list[SongResult]:
    """Query selected custom-song sources and return combined results."""
    results: list[SongResult] = []
    for src in sources:
        key = src.lower()
        try:
            if key == "rhythmverse":
                results.extend(search_rhythmverse(query, limit=limit))
            elif key == "ccdg":
                results.extend(search_ccdg(query, ccdg_url=ccdg_url, limit=limit))
            elif key == "reddit":
                results.extend(search_reddit(query, limit=limit))
        except Exception as exc:
            print(f"Warning: {src} lookup failed for '{query}': {exc}", file=sys.stderr)
    return results


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Discover Argentinian custom songs across RhythmVerse, CCDG, and Reddit."
    )
    parser.add_argument("--query", required=True, help="Artist or song query (e.g. 'Patricio Rey')")
    parser.add_argument(
        "--sources",
        nargs="+",
        default=["rhythmverse", "ccdg", "reddit"],
        choices=["rhythmverse", "ccdg", "reddit"],
        help="Sources to search",
    )
    parser.add_argument("--ccdg-url", help="Optional custom CCDG search URL template with {query}")
    parser.add_argument("--limit", type=int, default=10, help="Max results per source")
    parser.add_argument("--target-dir", default=".", help="Target archive repository directory")
    parser.add_argument("--dry-run", action="store_true", help="Print findings without writing files")
    parser.add_argument("--commit", action="store_true", help="Commit written files to Git")
    parser.add_argument("--push", action="store_true", help="Push committed changes to origin/main")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    songs = collect_songs(args.query, args.sources, limit=args.limit, ccdg_url=args.ccdg_url)
    if not songs:
        print(f"No songs found for '{args.query}'.")
        return 0

    analyzed = [(song, analyze_link_redirect(song.download_url)) for song in songs]
    if args.dry_run:
        for song, analysis in analyzed:
            print(
                f"[{song.source}] {song.artist} - {song.song} -> {analysis.final_url} "
                f"(status={analysis.status_code}, valid={analysis.redirects_to_song})"
            )
        return 0

    target_dir = Path(args.target_dir).resolve()
    written = save_song_entries(analyzed, target_dir)
    print(f"Saved {len(analyzed)} song entry/entries into {target_dir / 'songs'}.")

    if args.commit:
        committed = commit_and_push(
            target_dir,
            written,
            message=f"feat: index {len(analyzed)} custom song(s) for '{args.query}'",
            push=args.push,
        )
        print("Committed changes to Git." if committed else "No new changes to commit.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
