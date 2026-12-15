"""Offline unit tests for Proyecto Cambalache scraper, redirect analyzer, and Git committer."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from cambalache_scraper import (  # noqa: E402
    RedirectAnalysis,
    SongResult,
    analyze_link_redirect,
    commit_and_push,
    parse_ccdg_payload,
    parse_reddit_listing,
    parse_rhythmverse_html,
    sanitize_filename,
    save_song_entries,
)


class TestCambalacheScraper(unittest.TestCase):
    def test_sanitize_filename(self) -> None:
        self.assertEqual(
            sanitize_filename('Patricio Rey / "Los Redondos"?', "Ji Ji Ji: Live*"),
            "Patricio Rey Los Redondos - Ji Ji Ji Live.md",
        )

    def test_parse_rhythmverse_html(self) -> None:
        sample = '<a href="/songfile/12345">Patricio Rey - Ji Ji Ji</a>'
        results = parse_rhythmverse_html(sample)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].artist, "Patricio Rey")
        self.assertEqual(results[0].song, "Ji Ji Ji")
        self.assertEqual(results[0].download_url, "https://rhythmverse.co/songfile/12345")

    def test_parse_ccdg_payload_json(self) -> None:
        payload = {
            "data": [
                {
                    "artist": "Soda Stereo",
                    "name": "De Musica Ligera",
                    "charter": "Tester",
                    "md5": "abc999",
                }
            ]
        }
        results = parse_ccdg_payload(payload)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].download_url, "https://www.enchor.us/chart/abc999")
        self.assertEqual(results[0].charter, "Tester")

    def test_parse_reddit_listing_extracts_drive_link(self) -> None:
        payload = {
            "data": {
                "children": [
                    {
                        "data": {
                            "title": "Charly Garcia - Demoliendo Hoteles",
                            "selftext": "Chart here: https://drive.google.com/file/d/123/view",
                            "permalink": "/r/CloneHero/comments/xyz/charly/",
                            "author": "charter_ar",
                            "subreddit": "CloneHero",
                        }
                    }
                ]
            }
        }
        results = parse_reddit_listing(payload)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].artist, "Charly Garcia")
        self.assertEqual(results[0].song, "Demoliendo Hoteles")
        self.assertEqual(results[0].download_url, "https://drive.google.com/file/d/123/view")

    def test_analyze_link_redirect_recognizes_song_host(self) -> None:
        fake_resp = MagicMock()
        fake_resp.geturl.return_value = "https://rhythmverse.co/songfile/98765"
        fake_resp.status = 200
        fake_resp.headers = {"Content-Type": "text/html; charset=utf-8"}
        fake_resp.__enter__.return_value = fake_resp

        fake_opener = MagicMock()
        fake_opener.open.return_value = fake_resp

        analysis = analyze_link_redirect("https://short.link/song", opener=fake_opener)
        self.assertTrue(analysis.redirects_to_song)
        self.assertEqual(analysis.status_code, 200)
        self.assertEqual(analysis.final_url, "https://rhythmverse.co/songfile/98765")

    def test_save_song_entries_and_deduplication(self) -> None:
        song = SongResult(
            artist="Patricio Rey",
            song="Tarea Fina",
            download_url="https://rhythmverse.co/songfile/555",
            source="RhythmVerse",
            charter="HipolitoB",
        )
        analysis = RedirectAnalysis(
            original_url="https://rhythmverse.co/songfile/555",
            final_url="https://rhythmverse.co/songfile/555",
            status_code=200,
            redirects_to_song=True,
            reason="Resolved to recognized rhythm-game/download host",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            written = save_song_entries([(song, analysis)], root)
            self.assertTrue((root / "songs" / "Patricio Rey - Tarea Fina.md").exists())
            self.assertEqual(len(written), 2)
            # Saving again should deduplicate catalog/index.json
            save_song_entries([(song, analysis)], root)
            catalog = json.loads((root / "catalog" / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(len(catalog["songs"]), 1)

    def test_commit_and_push_runs_git(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            song_file = root / "songs" / "Test - Song.md"
            song_file.parent.mkdir(parents=True)
            song_file.write_text("# Test", encoding="utf-8")

            with patch("cambalache_scraper.subprocess.run") as mock_run:
                mock_run.side_effect = [
                    MagicMock(returncode=0),  # git add
                    MagicMock(returncode=1),  # git diff --cached --quiet (changes staged)
                    MagicMock(returncode=0),  # git commit
                ]
                committed = commit_and_push(root, [song_file], "feat: add song", push=False)
                self.assertTrue(committed)
                self.assertEqual(mock_run.call_count, 3)


if __name__ == "__main__":
    unittest.main()
