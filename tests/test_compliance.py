"""Aggregate-only public artifact checks, also callable by exporters."""

import ast
from datetime import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PROHIBITED = frozenset({
    "occurred_at", "occurredat", "timestamp", "grid_event_id", "sequencenumber",
    "player_id", "frame_before", "frame_after", "interpolated", "velocity",
})
RESTRICTED = {".zst", ".jsonl", ".parquet", ".sqlite", ".db", ".duckdb"}
IMAGE_URL = re.compile(
    r"media\.valorant-api\.com|valorant-api\.com/v1/maps\b|"
    r"(?:(?:https?:)?//)?(?:[\w-]+\.)*(?:riotgames\.com|riotcdn\.net|"
    r"pvp\.net|playvalorant\.com)/[^\s\"'<>]*?\.(?:png|webp)\b",
    re.IGNORECASE,
)
WEB_KEY = re.compile(
    r"""(?<![\w$])(?:["'`])?(%s)(?:["'`])?\s*:""" % "|".join(sorted(PROHIBITED)),
    re.IGNORECASE,
)
JS_LITERAL_TOKEN = re.compile(
    r"""("(?:\\.|[^"\\])*")|('(?:\\.|[^'\\])*')|([A-Za-z_$][\w$]*)(?=\s*:)"""
)
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[Tt ]|$)")
PERSON_KEYS = {"player", "playername", "playerid", "actor", "actorid", "target", "participant"}
TIME_KEYS = {"time", "ts", "datetime", "date", "eventtime", "occurred", "timestamp"}
POSITION_KEYS = {"position", "coordinates", "coords", "location", "pos", "rawposition"}
X_KEYS = {"x", "rawx", "worldx", "positionx", "coordx"}
Y_KEYS = {"y", "rawy", "worldy", "positiony", "coordy"}


def number(value):
    return type(value) in (int, float)


def iso_datetime(value):
    if not isinstance(value, str) or not ISO.match(value):
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def canonical_fields(value):
    return {re.sub(r"[^a-z0-9]", "", key.casefold()): item for key, item in value.items()}


def has_xy(value):
    if isinstance(value, (tuple, list)):
        return len(value) in (2, 3) and all(map(number, value))
    if isinstance(value, dict):
        fields = canonical_fields(value)
        return (any(number(fields.get(key)) for key in X_KEYS)
                and any(number(fields.get(key)) for key in Y_KEYS))
    return False


def is_triplet(value):
    if isinstance(value, dict):
        fields = canonical_fields(value)
        person = any(fields.get(key) is not None for key in PERSON_KEYS)
        time = (any(number(fields.get(key)) for key in TIME_KEYS)
                or any(map(iso_datetime, fields.values())))
        position = (has_xy(value) or any(has_xy(fields.get(key)) for key in POSITION_KEYS)
                    or any(has_xy(fields.get(key)) for key in PERSON_KEYS))
        return person and time and position
    if isinstance(value, (tuple, list)) and len(value) in (3, 4, 5):
        time, person, *position = value
        epoch = number(time) and 1_000_000_000 <= time <= 9_999_999_999_999
        if (epoch or iso_datetime(time)) and isinstance(person, (int, str, dict)):
            return has_xy(position[0]) if len(position) == 1 else has_xy(position)
    return False


def scan_json_compliance(data):
    """Return a list of violations with JSON paths, without printing values."""
    violations = []

    def scan(value, path):
        if is_triplet(value):
            violations.append(f"{path}: event-level triplet")
        if isinstance(value, dict):
            for key, item in value.items():
                if key.casefold() in PROHIBITED:
                    violations.append(f"{path}: prohibited key {key}")
                if IMAGE_URL.search(key):
                    violations.append(f"{path}: prohibited image URL in key")
                scan(item, f"{path}.{key}" if re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*", key)
                     else f"{path}.<key>")
        elif isinstance(value, (tuple, list)):
            for index, item in enumerate(value):
                scan(item, f"{path}[{index}]")
        elif isinstance(value, str) and IMAGE_URL.search(value):
            violations.append(f"{path}: prohibited image URL")

    scan(data, "$")
    return violations


def web_text_violations(content):
    if WEB_KEY.search(content):
        yield "prohibited key in public text"
    # Also check JSON embedded in HTML or JavaScript without flagging prose dates.
    def json_token(match):
        double_quoted, single_quoted, bare_key = match.groups()
        if double_quoted is not None:
            return double_quoted
        if bare_key is not None:
            return json.dumps(bare_key)
        try:
            return json.dumps(ast.literal_eval(single_quoted))
        except (SyntaxError, ValueError):
            return single_quoted

    content = JS_LITERAL_TOKEN.sub(json_token, content)
    decoder = json.JSONDecoder()
    end = 0
    for start in re.finditer(r"[{\[]", content):
        if start.start() < end:
            continue
        try:
            data, end = decoder.raw_decode(content, start.start())
        except ValueError:
            continue
        yield from scan_json_compliance(data)


def restricted_path(path):
    parts = tuple(part.casefold() for part in path.parts)
    return (any(suffix.casefold() in RESTRICTED for suffix in path.suffixes)
            or ("meta" in parts[:-1] and path.suffix.casefold() == ".csv")
            or "stl-hackathon-2026-grid-starter" in parts)


def scan_directory_compliance(root_dir):
    """Scan project files, including untracked public files and staged data paths."""
    root = Path(root_dir).resolve()
    violations = []
    tracked = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "."],
                             capture_output=True, check=False)
    if tracked.returncode == 0:
        for filename in os.fsdecode(tracked.stdout).split("\0"):
            if filename:
                path = Path(filename)
                if restricted_path(path) or path.parts[0] == "data_local":
                    violations.append(f"{path}: restricted tracked path")
    elif b"not a git repository" not in tracked.stderr:
        violations.append("could not inspect the Git index")

    for directory, dirs, files in os.walk(root):
        folder = Path(directory).relative_to(root)
        dirs[:] = sorted(set(dirs) - {".git", "__pycache__"}
                         - ({"data_local", ".venv"} if folder == Path(".") else set()))
        for filename in sorted(files + [name for name in dirs if (root / folder / name).is_symlink()]):
            path = folder / filename
            if restricted_path(path):
                violations.append(f"{path}: restricted file")
                continue
            public = path.parts[0] == "web"
            code = path.parts[0] in {"pipeline", "web", "tests"}
            json_file = path.suffix.casefold() == ".json"
            if not (code or json_file):
                continue
            if (root / path).is_symlink():
                violations.append(f"{path}: symbolic link in inspected files")
                continue
            content = (root / path).read_bytes().decode("utf-8-sig", errors="replace")
            if code and path != Path("tests/test_compliance.py") and IMAGE_URL.search(content):
                violations.append(f"{path}: prohibited image URL")
            if json_file:
                try:
                    data = json.loads(content)
                except ValueError:
                    violations.append(f"{path}: invalid JSON")
                else:
                    violations.extend(f"{path}: {issue}" for issue in scan_json_compliance(data))
            elif public:
                violations.extend(f"{path}: {issue}" for issue in web_text_violations(content))
    return violations


class ComplianceTests(unittest.TestCase):
    def test_project(self):
        violations = scan_directory_compliance(ROOT)
        self.assertFalse(violations, "\n".join(violations))

    def test_nested_prohibited_key(self):
        self.assertTrue(scan_json_compliance({"maps": [{"frame_after": None}]}))

    def test_event_triplets(self):
        date = "2026-01-02T03:04:05Z"
        for event in (
            {"time": date, "player": "example", "raw_x": 1234, "raw_y": -5678},
            {"datetime": date, "actor": {"name": "example"}, "position": [1234, -5678]},
            [date, "example", 1234, -5678],
        ):
            with self.subTest(event_type=type(event)):
                self.assertTrue(scan_json_compliance({"records": [event]}))

    def test_scraped_artwork(self):
        for url in (
            "https://media.valorant-api.com/maps/example.png",
            "https://valorant-api.com/v1/maps",
            "https://cdn.riotgames.com/example.webp",
        ):
            self.assertTrue(scan_json_compliance({"image": url}))

    def test_public_script(self):
        self.assertTrue(list(web_text_violations("const data = {player_id: 42};")))
        self.assertTrue(list(web_text_violations(
            'const data = ["2026-01-02T03:04:05Z", "example", [1234, -5678]];'
        )))

        self.assertTrue(list(web_text_violations(
            "const data = {time: '2026-01-02T03:04:05Z', player: 'example', x: 1234, y: -5678};"
        )))

    def test_accepts_aggregates(self):
        self.assertEqual(scan_json_compliance({
            "as_of": "2026-01-02", "player": "example", "cx": 1, "cy": -2,
            "polygons": [[[.1, .2], [.2, .2], [.2, .3], [.1, .2]]],
        }), [])
