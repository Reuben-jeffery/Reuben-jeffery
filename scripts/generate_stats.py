#!/usr/bin/env python3
"""Generate the GitHub stats cards shown on the profile README.

Reads live data from the GitHub GraphQL API and writes three SVG cards to
assets/: stats.svg, top-langs.svg and streak.svg. Run by the
.github/workflows/update-stats.yml workflow; can also be run locally:

    GITHUB_TOKEN=$(gh auth token) python3 scripts/generate_stats.py

Uses only the Python standard library.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import urllib.request
from html import escape
from pathlib import Path

USERNAME = os.environ.get("GH_USERNAME", "Reuben-jeffery")
OUT_DIR = Path(__file__).resolve().parent.parent / "assets"

# Languages that only appear because third-party library code (e.g. a committed
# virtualenv) lives in some repos. They are not languages written by hand.
EXCLUDED_LANGUAGES = {
    "C", "C++", "Cython", "Fortran", "Meson", "CMake", "Roff", "Smarty",
    "Batchfile", "PowerShell", "Mako", "Jinja", "Go Template",
}
# Repos whose language mix should not count (the profile repo itself).
EXCLUDED_REPOS = {USERNAME}
TOP_LANGS = 6

# Theme, matching assets/banner.svg
BG_FROM, BG_TO = "#0f2027", "#2c5364"
ACCENT, ACCENT_2 = "#2bbc8a", "#38bdf8"
TEXT, MUTED = "#ffffff", "#9fc3bb"
FONT = "'Segoe UI', Ubuntu, 'Helvetica Neue', Arial, sans-serif"

LANG_COLOURS = {
    "Python": "#3572A5", "HTML": "#e34c26", "JavaScript": "#f1e05a",
    "HCL": "#844FBA", "Shell": "#89e051", "CSS": "#663399",
    "Dockerfile": "#384d54", "TypeScript": "#3178c6", "Go": "#00ADD8",
    "Jupyter Notebook": "#DA5B0B", "SQL": "#e38c00", "YAML": "#cb171e",
}


# --------------------------------------------------------------------------- #
# GitHub API
# --------------------------------------------------------------------------- #
def graphql(query: str, variables: dict | None = None) -> dict:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        sys.exit("GITHUB_TOKEN is not set")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={"Authorization": f"bearer {token}", "User-Agent": "profile-stats"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = json.load(resp)
    if body.get("errors"):
        sys.exit(f"GraphQL error: {body['errors']}")
    return body["data"]


def fetch_profile() -> dict:
    q = """
    query($login: String!) {
      user(login: $login) {
        name
        createdAt
        followers { totalCount }
        pullRequests { totalCount }
        issues { totalCount }
        repositoriesContributedTo(contributionTypes: [COMMIT, PULL_REQUEST, ISSUE]) { totalCount }
        contributionsCollection { totalCommitContributions restrictedContributionsCount }
        repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
          totalCount
          nodes {
            name
            stargazerCount
            languages(first: 20, orderBy: {field: SIZE, direction: DESC}) {
              edges { size node { name color } }
            }
          }
        }
      }
    }"""
    return graphql(q, {"login": USERNAME})["user"]


def fetch_calendar(created_at: str) -> dict[dt.date, int]:
    """Daily contribution counts from account creation until today."""
    q = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar { weeks { contributionDays { date contributionCount } } }
        }
      }
    }"""
    start = dt.datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    now = dt.datetime.now(dt.timezone.utc)
    days: dict[dt.date, int] = {}
    while start < now:
        end = min(start + dt.timedelta(days=365), now)
        data = graphql(q, {"login": USERNAME, "from": start.isoformat(), "to": end.isoformat()})
        weeks = data["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
        for w in weeks:
            for d in w["contributionDays"]:
                days[dt.date.fromisoformat(d["date"])] = d["contributionCount"]
        start = end
    return dict(sorted(days.items()))


# --------------------------------------------------------------------------- #
# Calculations
# --------------------------------------------------------------------------- #
def language_shares(repos: list[dict]) -> list[tuple[str, float, str]]:
    """Each repo contributes equally (its language mix sums to 1).

    Weighting by raw bytes lets one repo with committed library code drown out
    everything else, so every repo gets the same say instead.
    """
    totals: dict[str, float] = {}
    colours: dict[str, str] = {}
    for repo in repos:
        if repo["name"] in EXCLUDED_REPOS:
            continue
        edges = [e for e in repo["languages"]["edges"] if e["node"]["name"] not in EXCLUDED_LANGUAGES]
        repo_total = sum(e["size"] for e in edges)
        if not repo_total:
            continue
        for e in edges:
            name = e["node"]["name"]
            totals[name] = totals.get(name, 0) + e["size"] / repo_total
            colours[name] = LANG_COLOURS.get(name) or e["node"]["color"] or ACCENT
    grand = sum(totals.values()) or 1
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:TOP_LANGS]
    return [(n, 100 * s / grand, colours[n]) for n, s in ranked]


def streaks(days: dict[dt.date, int]) -> dict:
    today = dt.datetime.now(dt.timezone.utc).date()
    total = sum(days.values())

    longest = (0, None, None)
    run, run_start = 0, None
    for day, count in days.items():
        if count > 0:
            run_start = day if run == 0 else run_start
            run += 1
            if run > longest[0]:
                longest = (run, run_start, day)
        else:
            run = 0

    # Current streak: today counts if it has contributions, otherwise the streak
    # is still alive if yesterday had some.
    current, cur_start, cur_end = 0, None, None
    day = today if days.get(today, 0) > 0 else today - dt.timedelta(days=1)
    while days.get(day, 0) > 0:
        current += 1
        cur_start = day
        cur_end = cur_end or day
        day -= dt.timedelta(days=1)

    first = next(iter(days), today)
    return {
        "total": total, "since": first,
        "current": current, "current_range": (cur_start, cur_end),
        "longest": longest[0], "longest_range": (longest[1], longest[2]),
    }


def fmt_date(d: dt.date | None) -> str:
    return d.strftime("%b %-d, %Y") if d else ""


def fmt_range(r: tuple) -> str:
    a, b = r
    if not a:
        return "No active streak"
    return fmt_date(a) if a == b else f"{fmt_date(a)} – {fmt_date(b)}"


# --------------------------------------------------------------------------- #
# SVG rendering
# --------------------------------------------------------------------------- #
def card(width: int, height: int, title: str, body: str) -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{BG_FROM}"/><stop offset="100%" stop-color="{BG_TO}"/>
    </linearGradient>
    <linearGradient id="accent" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="{ACCENT}"/><stop offset="100%" stop-color="{ACCENT_2}"/>
    </linearGradient>
    <style>
      text {{ font-family: {FONT}; }}
      .title {{ font-size: 18px; font-weight: 700; fill: {ACCENT}; }}
      .label {{ font-size: 14px; fill: {MUTED}; }}
      .value {{ font-size: 15px; font-weight: 700; fill: {TEXT}; }}
      .big   {{ font-size: 30px; font-weight: 800; fill: {TEXT}; }}
      .small {{ font-size: 12px; fill: {MUTED}; }}
      .fade  {{ animation: fade .8s ease-out both; }}
      @keyframes fade {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
    </style>
  </defs>
  <rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="12" fill="url(#bg)" stroke="#2bbc8a" stroke-opacity="0.35"/>
  <text class="title" x="24" y="36">{escape(title)}</text>
  <rect x="24" y="46" width="48" height="3" rx="1.5" fill="url(#accent)"/>
{body}
</svg>
"""


ICONS = {  # simple 16x16 glyph paths (octicon-style)
    "star": "M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 .416 1.279l-3.046 2.97.719 4.192a.75.75 0 0 1-1.088.791L8 12.347l-3.766 1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z",
    "commit": "M11.93 8.5a4.002 4.002 0 0 1-7.86 0H.75a.75.75 0 0 1 0-1.5h3.32a4.002 4.002 0 0 1 7.86 0h3.32a.75.75 0 0 1 0 1.5Zm-1.43-.75a2.5 2.5 0 1 0-5 0 2.5 2.5 0 0 0 5 0Z",
    "pr": "M1.5 3.25a2.25 2.25 0 1 1 3 2.122v5.256a2.251 2.251 0 1 1-1.5 0V5.372A2.25 2.25 0 0 1 1.5 3.25Zm5.677-.177L9.573.677A.25.25 0 0 1 10 .854V2.5h1A2.5 2.5 0 0 1 13.5 5v5.628a2.251 2.251 0 1 1-1.5 0V5a1 1 0 0 0-1-1h-1v1.646a.25.25 0 0 1-.427.177L7.177 3.427a.25.25 0 0 1 0-.354Z",
    "issue": "M8 9.5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3ZM8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0ZM1.5 8a6.5 6.5 0 1 0 13 0 6.5 6.5 0 0 0-13 0Z",
    "repo": "M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8ZM5 12.25a.25.25 0 0 1 .25-.25h3.5a.25.25 0 0 1 .25.25v3.25a.25.25 0 0 1-.4.2l-1.45-1.087a.25.25 0 0 0-.3 0L5.4 15.7a.25.25 0 0 1-.4-.2Z",
    "people": "M2 5.5a3.5 3.5 0 1 1 5.898 2.549 5.508 5.508 0 0 1 3.034 4.084.75.75 0 1 1-1.482.235 4 4 0 0 0-7.9 0 .75.75 0 0 1-1.482-.236A5.507 5.507 0 0 1 3.102 8.05 3.493 3.493 0 0 1 2 5.5ZM11 4a3.001 3.001 0 0 1 2.22 5.018 5.01 5.01 0 0 1 2.56 3.012.749.749 0 0 1-.885.954.752.752 0 0 1-.549-.514 3.507 3.507 0 0 0-2.522-2.372.75.75 0 0 1-.574-.73v-.352a.75.75 0 0 1 .416-.672A1.5 1.5 0 0 0 11 5.5.75.75 0 0 1 11 4Zm-5.5-.5a2 2 0 1 0-.001 3.999A2 2 0 0 0 5.5 3.5Z",
}


def stats_svg(p: dict) -> str:
    stars = sum(r["stargazerCount"] for r in p["repositories"]["nodes"])
    cc = p["contributionsCollection"]
    rows = [
        ("commit", "Commits (last year)", cc["totalCommitContributions"] + cc["restrictedContributionsCount"]),
        ("pr", "Pull requests", p["pullRequests"]["totalCount"]),
        ("repo", "Public repositories", p["repositories"]["totalCount"]),
        ("star", "Stars earned", stars),
        ("issue", "Issues opened", p["issues"]["totalCount"]),
        ("people", "Contributed to (last year)", p["repositoriesContributedTo"]["totalCount"]),
    ]
    body = []
    for i, (icon, label, value) in enumerate(rows):
        col, row = i % 2, i // 2
        x, y = 24 + col * 236, 84 + row * 40
        body.append(
            f'  <g class="fade" style="animation-delay:{i * 0.12:.2f}s" transform="translate({x},{y})">'
            f'<path transform="translate(0,-12)" fill="{ACCENT}" d="{ICONS[icon]}"/>'
            f'<text class="label" x="26" y="0">{escape(label)}</text>'
            f'<text class="value" x="210" y="0" text-anchor="end">{value}</text></g>'
        )
    name = p.get("name") or USERNAME
    return card(495, 210, f"{name}'s GitHub Stats", "\n".join(body))


def langs_svg(langs: list[tuple[str, float, str]]) -> str:
    width = 440
    bar_w = width - 48
    body, x = [], 24.0
    body.append(f'  <clipPath id="bar"><rect x="24" y="70" width="{bar_w}" height="10" rx="5"/></clipPath>')
    body.append('  <g clip-path="url(#bar)">')
    for name, pct, colour in langs:
        w = bar_w * pct / 100
        body.append(f'    <rect x="{x:.2f}" y="70" width="{w + 0.5:.2f}" height="10" fill="{colour}"/>')
        x += w
    body.append("  </g>")
    for i, (name, pct, colour) in enumerate(langs):
        col, row = i % 2, i // 2
        cx, cy = 30 + col * 200, 112 + row * 30
        body.append(
            f'  <g class="fade" style="animation-delay:{i * 0.1:.2f}s">'
            f'<circle cx="{cx}" cy="{cy - 5}" r="5" fill="{colour}"/>'
            f'<text class="label" x="{cx + 12}" y="{cy}">{escape(name)}</text>'
            f'<text class="value" x="{cx + 182}" y="{cy}" text-anchor="end">{pct:.1f}%</text></g>'
        )
    return card(width, 210, "Most Used Languages", "\n".join(body))


def streak_svg(s: dict) -> str:
    cols = [
        ("Total Contributions", str(s["total"]), f"{fmt_date(s['since'])} – Present"),
        ("Current Streak", f"{s['current']} day{'s' if s['current'] != 1 else ''}", fmt_range(s["current_range"])),
        ("Longest Streak", f"{s['longest']} day{'s' if s['longest'] != 1 else ''}", fmt_range(s["longest_range"])),
    ]
    width, col_w = 900, 284
    body = []
    for i, (label, big, small) in enumerate(cols):
        cx = 24 + col_w * i + col_w / 2
        if i:
            body.append(f'  <line x1="{24 + col_w * i}" y1="72" x2="{24 + col_w * i}" y2="150" stroke="{MUTED}" stroke-opacity="0.25"/>')
        colour = ACCENT if i == 1 else TEXT
        body.append(
            f'  <g class="fade" style="animation-delay:{i * 0.15:.2f}s">'
            f'<text class="big" x="{cx}" y="104" text-anchor="middle" style="fill:{colour}">{escape(big)}</text>'
            f'<text class="label" x="{cx}" y="130" text-anchor="middle">{escape(label)}</text>'
            f'<text class="small" x="{cx}" y="150" text-anchor="middle">{escape(small)}</text></g>'
        )
    return card(width, 175, "Contribution Streak", "\n".join(body))


def main() -> None:
    profile = fetch_profile()
    calendar = fetch_calendar(profile["createdAt"])
    OUT_DIR.mkdir(exist_ok=True)
    (OUT_DIR / "stats.svg").write_text(stats_svg(profile))
    (OUT_DIR / "top-langs.svg").write_text(langs_svg(language_shares(profile["repositories"]["nodes"])))
    (OUT_DIR / "streak.svg").write_text(streak_svg(streaks(calendar)))
    print("Wrote stats.svg, top-langs.svg, streak.svg to", OUT_DIR)


if __name__ == "__main__":
    main()
