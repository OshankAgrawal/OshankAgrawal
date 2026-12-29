"""
Generate comprehensive GitHub profile analytics SVG charts and update README.md.

Charts generated in ./assets/:
  - summary_card.svg     : Total commits, this year/month/week/today, streaks, PRs, issues, stars, forks, repos
  - languages_pie.svg    : Programming language ratio (donut/pie chart with percentages)
  - top_repos.svg        : Top repositories ranked by commit count (horizontal bar chart)
  - monthly_commits.svg  : Monthly commit activity over the past 12 months (bar chart)

Usage:
  export GITHUB_USERNAME=OshankAgrawal
  export GITHUB_TOKEN=ghp_xxx   # Optional but recommended for GraphQL stats & higher rate limits
  python scripts/generate_analytics.py
"""

from __future__ import annotations

import os
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import requests

# Configure monospace font globally for all matplotlib charts
plt.rcParams["font.family"] = "monospace"
plt.rcParams["font.monospace"] = [
    "JetBrains Mono",
    "Fira Code",
    "DejaVu Sans Mono",
    "Liberation Mono",
    "Consolas",
]
FONT_FAMILY_SVG = "'JetBrains Mono', 'Fira Code', 'DejaVu Sans Mono', Consolas, monospace"

# ---------------------------------------------------------------------------
# Configuration & Theme (Light Glassmorphism — Coastal Sage palette)
# ---------------------------------------------------------------------------
USERNAME = os.getenv("GITHUB_USERNAME", "OshankAgrawal").strip()
TOKEN = os.getenv("GITHUB_TOKEN", "").strip()

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
README_PATH = ROOT / "README.md"

BG_COLOR = "#eaf5f3"
CARD_COLOR = "#ffffff"
BORDER_COLOR = "#cbd5e1"
TEXT_COLOR = "#0f172a"
MUTED_COLOR = "#475569"
ACCENT_BLUE = "#0f766e"
ACCENT_CYAN = "#0284c7"
ACCENT_GREEN = "#15803d"
ACCENT_PURPLE = "#0d9488"
ACCENT_ORANGE = "#dc6b4a"

LANGUAGE_COLORS = {
    "Python": "#0284c7",
    "JavaScript": "#d9a406",
    "TypeScript": "#0369a1",
    "Java": "#15803d",
    "C++": "#365314",
    "C": "#52796f",
    "HTML": "#dc6b4a",
    "CSS": "#38bdf8",
    "Jupyter Notebook": "#0d9488",
    "Shell": "#16a34a",
    "Dockerfile": "#0369a1",
    "SQL": "#ca8a04",
    "EJS": "#52796f",
    "Go": "#0ea5e9",
    "Rust": "#b45309",
    "Other": "#94a3b8",
}
FALLBACK_PALETTE = [
    "#0284c7", "#15803d", "#0d9488", "#d9a406",
    "#dc6b4a", "#38bdf8", "#52796f", "#0369a1",
]

# File extension mapping for source-file language counts (.ipynb counted as Python)
EXT_LANG_MAP = {
    ".py": "Python",
    ".ipynb": "Python",
    ".java": "Java",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".ejs": "EJS",
    ".sql": "SQL",
    ".c": "C",
    ".cpp": "C++",
    ".h": "C/C++",
    ".sh": "Shell",
    ".go": "Go",
    ".rs": "Rust",
    ".php": "PHP",
    ".rb": "Ruby",
    ".kt": "Kotlin",
    ".swift": "Swift",
    ".r": "R",
}
SKIP_DIRS = ("node_modules/", ".git/", "venv/", ".venv/", "__pycache__/", "dist/", "build/")

SESSION = requests.Session()
SESSION.headers.update({"Accept": "application/vnd.github+json"})
if TOKEN:
    SESSION.headers.update({"Authorization": f"Bearer {TOKEN}"})

REST_BASE = "https://api.github.com"
GRAPHQL_URL = "https://api.github.com/graphql"


# ---------------------------------------------------------------------------
# GitHub API Helpers
# ---------------------------------------------------------------------------
def rest_get(url: str, params: dict[str, Any] | None = None) -> Any:
    resp = SESSION.get(url, params=params, timeout=30)
    resp.raise_for_status()
    return resp


def paginate_rest(url: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    page = 1
    base_params = dict(params or {})
    base_params["per_page"] = 100
    while True:
        base_params["page"] = page
        data = rest_get(url, base_params).json()
        if not isinstance(data, list) or not data:
            break
        results.extend(data)
        if len(data) < 100:
            break
        page += 1
    return results


def fetch_user_profile() -> dict[str, Any]:
    return rest_get(f"{REST_BASE}/users/{USERNAME}").json()


def fetch_repositories() -> list[dict[str, Any]]:
    repos = paginate_rest(f"{REST_BASE}/users/{USERNAME}/repos", {"type": "owner"})
    return repos


def fetch_repo_file_languages(repo_full_name: str, default_branch: str) -> dict[str, int]:
    """Count source files per language on default branch (.ipynb counted as Python)."""
    counts: dict[str, int] = defaultdict(int)
    try:
        resp = SESSION.get(
            f"{REST_BASE}/repos/{repo_full_name}/git/trees/{default_branch}",
            params={"recursive": 1},
            timeout=30,
        )
        if resp.status_code in (404, 409):  # missing branch or empty repo
            return {}
        resp.raise_for_status()
        for item in resp.json().get("tree", []):
            if item.get("type") != "blob":
                continue
            path = item.get("path", "")
            if any(sd in path for sd in SKIP_DIRS):
                continue
            base = os.path.basename(path).lower()
            if base == "dockerfile":
                counts["Dockerfile"] += 1
                continue
            _, ext = os.path.splitext(base)
            if ext in EXT_LANG_MAP:
                counts[EXT_LANG_MAP[ext]] += 1
    except requests.RequestException:
        return {}
    return dict(counts)


def fetch_repo_commit_count(repo_full_name: str, default_branch: str) -> int:
    """Count total commits on default branch efficiently via Link header pagination."""
    try:
        resp = SESSION.get(
            f"{REST_BASE}/repos/{repo_full_name}/commits",
            params={"sha": default_branch, "per_page": 1},
            timeout=30,
        )
        if resp.status_code == 409:  # empty repository
            return 0
        resp.raise_for_status()
        link = resp.headers.get("Link", "")
        match = re.search(r'[?&]page=(\d+)>;\s*rel="last"', link)
        if match:
            return int(match.group(1))
        data = resp.json()
        return len(data) if isinstance(data, list) else 0
    except requests.RequestException:
        return 0


def fetch_graphql_contributions(now: datetime) -> dict[str, Any] | None:
    """Fetch exact contribution counts, PRs, issues, and calendar using GraphQL."""
    if not TOKEN:
        return None

    year_start = datetime(now.year, 1, 1, tzinfo=timezone.utc).isoformat()
    year_end = now.isoformat()
    rolling_start = (now - timedelta(days=364)).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).isoformat()

    query = """
    query($login: String!, $yearStart: DateTime!, $yearEnd: DateTime!, $rollStart: DateTime!) {
      user(login: $login) {
        createdAt
        pullRequests { totalCount }
        issues { totalCount }
        repositoriesContributedTo(contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]) {
          totalCount
        }
        thisYear: contributionsCollection(from: $yearStart, to: $yearEnd) {
          totalCommitContributions
          restrictedContributionsCount
          totalPullRequestContributions
          totalIssueContributions
          totalRepositoryContributions
        }
        rolling: contributionsCollection(from: $rollStart, to: $yearEnd) {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
      }
    }
    """
    try:
        resp = SESSION.post(
            GRAPHQL_URL,
            json={
                "query": query,
                "variables": {
                    "login": USERNAME,
                    "yearStart": year_start,
                    "yearEnd": year_end,
                    "rollStart": rolling_start,
                },
            },
            timeout=30,
        )
        resp.raise_for_status()
        payload = resp.json()
        if "errors" in payload or not payload.get("data", {}).get("user"):
            return None
        return payload["data"]["user"]
    except requests.RequestException:
        return None


def fetch_all_time_commits_graphql(created_year: int, current_year: int) -> int | None:
    """Sum commit contributions across every calendar year since account creation."""
    if not TOKEN:
        return None
    total = 0
    for year in range(created_year, current_year + 1):
        y_start = f"{year}-01-01T00:00:00Z"
        y_end = f"{year}-12-31T23:59:59Z"
        query = """
        query($login: String!, $from: DateTime!, $to: DateTime!) {
          user(login: $login) {
            contributionsCollection(from: $from, to: $to) {
              totalCommitContributions
              restrictedContributionsCount
            }
          }
        }
        """
        try:
            resp = SESSION.post(
                GRAPHQL_URL,
                json={
                    "query": query,
                    "variables": {"login": USERNAME, "from": y_start, "to": y_end},
                },
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json().get("data", {}).get("user", {}).get("contributionsCollection", {})
            total += int(data.get("totalCommitContributions", 0))
            total += int(data.get("restrictedContributionsCount", 0))
        except requests.RequestException:
            return None
    return total


def compute_calendar_metrics(days: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Compute month/week/today commits, streaks, active days, and monthly buckets."""
    sorted_days = sorted(days, key=lambda d: d["date"])
    today_str = now.strftime("%Y-%m-%d")
    month_prefix = now.strftime("%Y-%m")
    week_ago = (now - timedelta(days=6)).strftime("%Y-%m-%d")

    commits_today = 0
    commits_this_week = 0
    commits_this_month = 0
    active_days = 0
    monthly: dict[str, int] = defaultdict(int)
    weekday_totals: dict[int, int] = defaultdict(int)

    longest_streak = 0
    running_streak = 0

    for day in sorted_days:
        date_str = day["date"]
        count = int(day["contributionCount"])
        dt = datetime.strptime(date_str, "%Y-%m-%d")
        monthly[date_str[:7]] += count
        weekday_totals[dt.weekday()] += count

        if date_str == today_str:
            commits_today += count
        if week_ago <= date_str <= today_str:
            commits_this_week += count
        if date_str.startswith(month_prefix):
            commits_this_month += count

        if count > 0:
            active_days += 1
            running_streak += 1
            longest_streak = max(longest_streak, running_streak)
        else:
            running_streak = 0

    # Current streak (allow today to be 0 if user hasn't committed yet today)
    current_streak = 0
    for day in reversed(sorted_days):
        if day["date"] > today_str:
            continue
        if day["contributionCount"] > 0:
            current_streak += 1
        elif day["date"] == today_str:
            continue
        else:
            break

    weekday_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    most_active_day = "N/A"
    if weekday_totals and max(weekday_totals.values()) > 0:
        best_idx = max(weekday_totals, key=lambda k: weekday_totals[k])
        most_active_day = weekday_names[best_idx]

    return {
        "commits_today": commits_today,
        "commits_this_week": commits_this_week,
        "commits_this_month": commits_this_month,
        "active_days": active_days,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "most_active_day": most_active_day,
        "monthly": dict(sorted(monthly.items())[-12:]),
    }


def fallback_commit_dates_from_repos(repos: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    """Fallback when no GraphQL token is available: inspect recent commits via REST."""
    since_iso = (now - timedelta(days=364)).strftime("%Y-%m-%dT00:00:00Z")
    day_counts: dict[str, int] = defaultdict(int)
    year_prefix = now.strftime("%Y")
    this_year = 0

    for repo in repos:
        if repo.get("fork"):
            continue
        try:
            commits = paginate_rest(
                f"{REST_BASE}/repos/{repo['full_name']}/commits",
                {"author": USERNAME, "since": since_iso},
            )
            for c in commits:
                date_str = c.get("commit", {}).get("author", {}).get("date", "")[:10]
                if not date_str:
                    continue
                day_counts[date_str] += 1
                if date_str.startswith(year_prefix):
                    this_year += 1
        except requests.RequestException:
            continue

    days = []
    for offset in range(365):
        d = (now - timedelta(days=364 - offset)).strftime("%Y-%m-%d")
        days.append({"date": d, "contributionCount": day_counts.get(d, 0)})

    metrics = compute_calendar_metrics(days, now)
    metrics["commits_this_year"] = this_year
    return metrics


# ---------------------------------------------------------------------------
# Chart Generators
# ---------------------------------------------------------------------------
def generate_summary_card(stats: dict[str, Any], out_path: Path) -> None:
    """Create a light Glassmorphism SVG dashboard card with key profile metrics."""
    updated = escape(stats["updated_at"])
    items = [
        ("Total Commits (All-Time)", f"{stats['total_commits']:,}", ACCENT_CYAN),
        (f"Commits in {stats['year']}", f"{stats['commits_this_year']:,}", ACCENT_BLUE),
        (f"Commits in {stats['month_label']}", f"{stats['commits_this_month']:,}", ACCENT_GREEN),
        ("Commits (Last 7 Days)", f"{stats['commits_this_week']:,}", ACCENT_PURPLE),
        ("Commits Today", f"{stats['commits_today']:,}", ACCENT_ORANGE),
        ("Current / Longest Streak", f"{stats['current_streak']}d / {stats['longest_streak']}d", ACCENT_CYAN),
        ("Public Repos (Owned)", f"{stats['owned_repos']:,} ({stats['total_repos']} total)", ACCENT_BLUE),
        ("Total Stars / Forks", f"{stats['total_stars']:,} / {stats['total_forks']:,}", ACCENT_ORANGE),
        ("Pull Requests / Issues", f"{stats['total_prs']:,} / {stats['total_issues']:,}", ACCENT_PURPLE),
        ("Active Days (1Y)", f"{stats['active_days']:,} / 365", ACCENT_GREEN),
        ("Most Active Day", f"{stats['most_active_day']}", ACCENT_CYAN),
        ("Followers / Following", f"{stats['followers']:,} / {stats['following']:,}", ACCENT_BLUE),
    ]

    width, height = 860, 326
    cols = 4
    card_w, card_h = 196, 66
    gap_x, gap_y = 14, 14
    start_x, start_y = 18, 64

    tiles_svg = []
    for idx, (label, value, color) in enumerate(items):
        r = idx // cols
        c = idx % cols
        x = start_x + c * (card_w + gap_x)
        y = start_y + r * (card_h + gap_y)
        tiles_svg.append(
            f'<g filter="url(#glass-shadow)">'
            f'<rect x="{x}" y="{y}" width="{card_w}" height="{card_h}" rx="12" '
            f'fill="#ffffff" fill-opacity="0.62" stroke="#ffffff" stroke-opacity="0.92" stroke-width="1.2"/>'
            f'</g>'
            f'<rect x="{x}" y="{y + 10}" width="4" height="{card_h - 20}" rx="2" fill="{color}" fill-opacity="0.9"/>'
            f'<text x="{x + 14}" y="{y + 24}" fill="{MUTED_COLOR}" font-size="10.2" '
            f'font-family="{FONT_FAMILY_SVG}">{escape(label)}</text>'
            f'<text x="{x + 14}" y="{y + 49}" fill="{TEXT_COLOR}" font-size="16" font-weight="700" '
            f'font-family="{FONT_FAMILY_SVG}">{escape(value)}</text>'
        )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="GitHub Analytics Summary">
  <defs>
    <linearGradient id="glass-bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#e4f4f6"/>
      <stop offset="50%" stop-color="#ecf6f1"/>
      <stop offset="100%" stop-color="#f5f7ec"/>
    </linearGradient>
    <filter id="orb-blur" x="-30%" y="-30%" width="160%" height="160%">
      <feGaussianBlur stdDeviation="36"/>
    </filter>
    <filter id="glass-shadow" x="-10%" y="-10%" width="120%" height="135%">
      <feDropShadow dx="0" dy="4" stdDeviation="6" flood-color="#64748b" flood-opacity="0.14"/>
    </filter>
    <clipPath id="card-clip">
      <rect width="{width}" height="{height}" rx="18"/>
    </clipPath>
  </defs>
  <g clip-path="url(#card-clip)">
    <rect width="{width}" height="{height}" fill="url(#glass-bg)"/>
    <circle cx="110" cy="40" r="110" fill="#38bdf8" fill-opacity="0.26" filter="url(#orb-blur)"/>
    <circle cx="760" cy="70" r="120" fill="#10b981" fill-opacity="0.22" filter="url(#orb-blur)"/>
    <circle cx="430" cy="300" r="130" fill="#d9a406" fill-opacity="0.16" filter="url(#orb-blur)"/>
    <rect x="8" y="8" width="{width - 16}" height="{height - 16}" rx="14" fill="#ffffff" fill-opacity="0.32" stroke="#ffffff" stroke-opacity="0.75" stroke-width="1.2"/>
    <text x="22" y="38" fill="{ACCENT_BLUE}" font-size="17" font-weight="700" font-family="{FONT_FAMILY_SVG}">
      {escape(USERNAME)} · GitHub Analytics Overview
    </text>
    <text x="{width - 22}" y="38" text-anchor="end" fill="{MUTED_COLOR}" font-size="10.2" font-family="{FONT_FAMILY_SVG}">
      Updated: {updated}
    </text>
    {"".join(tiles_svg)}
    <text x="22" y="{height - 16}" fill="{MUTED_COLOR}" font-size="9.5" font-family="{FONT_FAMILY_SVG}">
      Source: GitHub API ({escape(stats["data_source"])}) · Stars/Forks/Languages aggregated across non-fork owned repositories
    </text>
  </g>
  <rect width="{width}" height="{height}" rx="18" fill="none" stroke="#ffffff" stroke-opacity="0.95" stroke-width="2"/>
</svg>
"""
    out_path.write_text(svg, encoding="utf-8")


def _draw_donut(
    ax: Any,
    counts: dict[str, int],
    subtitle: str,
    center_top: str,
    center_bottom: str,
    legend_title: str,
) -> None:
    """Helper to draw one frosted Glassmorphism donut chart with its legend below."""
    ax.set_facecolor(BG_COLOR)
    filtered = {k: v for k, v in counts.items() if v > 0}
    total = sum(filtered.values())
    if total == 0:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", color=TEXT_COLOR, fontsize=12)
        ax.axis("off")
        return

    existing_other = filtered.pop("Other", 0)
    sorted_items = sorted(filtered.items(), key=lambda x: x[1], reverse=True)
    top_items = sorted_items[:7]
    other_sum = existing_other + sum(v for _, v in sorted_items[7:])
    if other_sum > 0:
        top_items.append(("Other", other_sum))

    labels = [name for name, _ in top_items]
    sizes = [val for _, val in top_items]
    colors = [
        LANGUAGE_COLORS.get(name, FALLBACK_PALETTE[i % len(FALLBACK_PALETTE)])
        for i, name in enumerate(labels)
    ]

    def _fmt_pct(pct: float) -> str:
        return f"{pct:.1f}%" if pct >= 6.0 else ""

    wedges, _, autotexts = ax.pie(
        sizes,
        colors=colors,
        startangle=140,
        radius=0.95,
        autopct=_fmt_pct,
        pctdistance=0.79,
        wedgeprops={"width": 0.40, "edgecolor": "#ffffff", "linewidth": 2.2, "alpha": 0.88},
    )
    light_slices = {"#d9a406", "#38bdf8", "#94a3b8", "#eab308", "#ca8a04"}
    for txt, col in zip(autotexts, colors):
        txt.set_color("#0f172a" if col.lower() in light_slices else "#ffffff")
        txt.set_fontsize(8.0)
        txt.set_fontweight("bold")
    ax.text(0, 0.06, center_top, ha="center", va="center", color=TEXT_COLOR, fontsize=11.5, fontweight="bold")
    ax.text(0, -0.11, center_bottom, ha="center", va="center", color=MUTED_COLOR, fontsize=9.2)
    ax.set_title(subtitle, color=TEXT_COLOR, fontsize=11.8, fontweight="bold", pad=8)

    legend_labels = [f"{name}: {val} ({val / total * 100:.1f}%)" for name, val in top_items]
    legend = ax.legend(
        wedges,
        legend_labels,
        title=legend_title,
        loc="upper center",
        bbox_to_anchor=(0.5, -0.02),
        ncol=1,
        frameon=True,
        facecolor="#ffffff",
        edgecolor="#ffffff",
        framealpha=0.72,
        labelcolor=TEXT_COLOR,
        fontsize=9.2,
        labelspacing=0.42,
    )
    legend.get_title().set_color(ACCENT_BLUE)
    legend.get_title().set_fontweight("bold")
    legend.get_title().set_fontsize(9.4)


def generate_languages_pie(
    file_counts: dict[str, int],
    repo_counts: dict[str, int],
    out_path: Path,
) -> None:
    """Create a light Glassmorphism dual-donut chart: by source files & by repositories."""
    fig, (ax_left, ax_right) = plt.subplots(1, 2, figsize=(9.4, 7.0), facecolor=BG_COLOR)
    fig.subplots_adjust(wspace=0.20, bottom=0.42, top=0.86)

    total_files = sum(file_counts.values())
    total_repos = sum(repo_counts.values())

    _draw_donut(
        ax_left,
        file_counts,
        "By Source Files (.ipynb → Python)",
        f"{total_files:,}",
        "files",
        "Codebase File Breakdown",
    )
    _draw_donut(
        ax_right,
        repo_counts,
        "By Repositories (Primary Language)",
        f"{total_repos:,}",
        "repos",
        "Project Mix Breakdown",
    )

    fig.suptitle(
        "Programming Language Ratio",
        color=ACCENT_BLUE,
        fontsize=15.5,
        fontweight="bold",
        y=0.95,
    )
    fig.text(
        0.5,
        0.015,
        "Excludes vendor/build dirs (node_modules, venv, dist, build) · Avoids byte inflation from notebook outputs",
        ha="center",
        va="bottom",
        color=MUTED_COLOR,
        fontsize=8.6,
    )

    fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)


def generate_top_repos_chart(repo_commits: list[dict[str, Any]], out_path: Path) -> None:
    """Create a light Glassmorphism horizontal bar chart of top 10 repositories by commit count."""
    top = [r for r in repo_commits if r["commits"] > 0][:10]
    fig, ax = plt.subplots(figsize=(8.6, max(3.6, 0.48 * len(top) + 1.4)), facecolor=BG_COLOR)
    ax.set_facecolor("#f8faff")

    if not top:
        ax.text(0.5, 0.5, "No commit data available", ha="center", va="center", color=TEXT_COLOR, fontsize=14)
        ax.axis("off")
        fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.2)
        plt.close(fig)
        return

    names = [r["name"][:28] + ("…" if len(r["name"]) > 28 else "") for r in reversed(top)]
    counts = [r["commits"] for r in reversed(top)]
    bar_colors = [
        LANGUAGE_COLORS.get(r["language"], ACCENT_BLUE)
        for r in reversed(top)
    ]

    bars = ax.barh(names, counts, color=bar_colors, edgecolor="#ffffff", linewidth=1.2, height=0.62, alpha=0.86)
    max_count = max(counts)

    for bar, count in zip(bars, counts):
        ax.text(
            bar.get_width() + max_count * 0.015,
            bar.get_y() + bar.get_height() / 2,
            f"{count:,}",
            va="center",
            ha="left",
            color=TEXT_COLOR,
            fontsize=9.8,
            fontweight="bold",
        )

    ax.set_xlim(0, max_count * 1.16)
    ax.set_title("Top Repositories by Number of Commits", color=ACCENT_BLUE, fontsize=14.5, fontweight="bold", pad=14)
    ax.set_xlabel("Commits (default branch)", color=MUTED_COLOR, fontsize=10)
    ax.tick_params(axis="x", colors=MUTED_COLOR, labelsize=9)
    ax.tick_params(axis="y", colors=TEXT_COLOR, labelsize=9.5)
    ax.grid(axis="x", linestyle="--", alpha=0.5, color=BORDER_COLOR)
    ax.set_axisbelow(True)

    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(BORDER_COLOR)

    fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)


def generate_monthly_commits_chart(monthly: dict[str, int], out_path: Path) -> None:
    """Create a light Glassmorphism bar chart of monthly commit contributions over the last 12 months."""
    fig, ax = plt.subplots(figsize=(8.6, 3.6), facecolor=BG_COLOR)
    ax.set_facecolor("#f8faff")

    if not monthly:
        ax.text(0.5, 0.5, "No monthly activity data available", ha="center", va="center", color=TEXT_COLOR, fontsize=14)
        ax.axis("off")
        fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.2)
        plt.close(fig)
        return

    labels = [datetime.strptime(m, "%Y-%m").strftime("%b '%y") for m in monthly.keys()]
    values = list(monthly.values())
    max_val = max(values) if values else 1

    bars = ax.bar(labels, values, color=ACCENT_CYAN, edgecolor="#ffffff", linewidth=1.2, width=0.62, alpha=0.84)
    for bar, val in zip(bars, values):
        if val > 0:
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + max(max_val * 0.02, 0.5),
                f"{val:,}",
                ha="center",
                va="bottom",
                color=TEXT_COLOR,
                fontsize=8.8,
                fontweight="bold",
            )

    ax.set_ylim(0, max(max_val * 1.22, 5))
    ax.set_title("Monthly Commit Activity (Last 12 Months)", color=ACCENT_BLUE, fontsize=14.5, fontweight="bold", pad=14)
    ax.set_ylabel("Commits / Contributions", color=MUTED_COLOR, fontsize=10)
    ax.tick_params(axis="x", colors=TEXT_COLOR, labelsize=8.8, rotation=25)
    ax.tick_params(axis="y", colors=MUTED_COLOR, labelsize=9)
    ax.grid(axis="y", linestyle="--", alpha=0.5, color=BORDER_COLOR)
    ax.set_axisbelow(True)

    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(BORDER_COLOR)

    fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)


# ---------------------------------------------------------------------------
# README Updater
# ---------------------------------------------------------------------------
def build_readme_block(
    stats: dict[str, Any],
    repo_commits: list[dict[str, Any]],
) -> str:
    top_rows = []
    for i, r in enumerate(repo_commits[:5], start=1):
        lang = r["language"] or "—"
        top_rows.append(
            f"| {i} | [{r['name']}]({r['url']}) | {lang} | **{r['commits']:,}** | {r['stars']:,} | {r['forks']:,} |"
        )
    table_body = "\n".join(top_rows) if top_rows else "| — | No data yet | — | — | — | — |"

    return f"""<!-- ANALYTICS_START -->
<div align="center">
  <img src="./assets/summary_card.svg" alt="GitHub Analytics Summary" width="100%" />
  <br /><br />
  <img src="./assets/languages_pie.svg" alt="Programming Language Ratio Pie Chart" width="100%" />
  <br /><br />
  <img src="./assets/top_repos.svg" alt="Top Repositories by Commits" width="100%" />
  <br /><br />
  <img src="./assets/monthly_commits.svg" alt="Monthly Commit Activity" width="100%" />
</div>

#### 🏆 Top 5 Repositories by Commits

| # | Repository | Primary Language | Commits | Stars | Forks |
| :-: | :--- | :--- | :---: | :---: | :---: |
{table_body}

<sub>Last updated automatically on **{stats['updated_at']}** via GitHub Actions.</sub>
<!-- ANALYTICS_END -->"""


def update_readme(block: str) -> None:
    raw = README_PATH.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        content = raw.decode("utf-16")
    else:
        content = raw.decode("utf-8-sig")
    pattern = re.compile(r"<!-- ANALYTICS_START -->.*?<!-- ANALYTICS_END -->", re.DOTALL)
    if pattern.search(content):
        new_content = pattern.sub(block, content)
    else:
        new_content = content.rstrip() + "\n\n" + block + "\n"
    README_PATH.write_text(new_content, encoding="utf-8")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)

    print(f"Fetching profile and repositories for @{USERNAME}...")
    profile = fetch_user_profile()
    repos = fetch_repositories()
    owned_non_fork = [r for r in repos if not r.get("fork")]

    # Language counts (by source files & by primary repo language) + per-repo commits
    file_lang_counts: dict[str, int] = defaultdict(int)
    repo_lang_counts: dict[str, int] = defaultdict(int)
    repo_commits: list[dict[str, Any]] = []
    total_stars = 0
    total_forks = 0

    for repo in owned_non_fork:
        full_name = repo["full_name"]
        default_branch = repo.get("default_branch") or "main"
        primary_lang = repo.get("language") or "Other"
        total_stars += int(repo.get("stargazers_count", 0))
        total_forks += int(repo.get("forks_count", 0))
        repo_lang_counts[primary_lang] += 1

        for lang, n_files in fetch_repo_file_languages(full_name, default_branch).items():
            file_lang_counts[lang] += int(n_files)

        commit_count = fetch_repo_commit_count(full_name, default_branch)
        repo_commits.append(
            {
                "name": repo["name"],
                "url": repo["html_url"],
                "language": primary_lang,
                "commits": commit_count,
                "stars": int(repo.get("stargazers_count", 0)),
                "forks": int(repo.get("forks_count", 0)),
            }
        )

    repo_commits.sort(key=lambda r: r["commits"], reverse=True)
    summed_repo_commits = sum(r["commits"] for r in repo_commits)

    # GraphQL exact stats (if token available), else REST fallback
    gql_user = fetch_graphql_contributions(now)
    if gql_user:
        data_source = "GraphQL"
        this_year_data = gql_user.get("thisYear", {})
        commits_this_year = int(this_year_data.get("totalCommitContributions", 0)) + int(
            this_year_data.get("restrictedContributionsCount", 0)
        )
        total_prs = int(gql_user.get("pullRequests", {}).get("totalCount", 0))
        total_issues = int(gql_user.get("issues", {}).get("totalCount", 0))

        weeks = gql_user.get("rolling", {}).get("contributionCalendar", {}).get("weeks", [])
        days = [day for week in weeks for day in week.get("contributionDays", [])]
        cal_metrics = compute_calendar_metrics(days, now)

        created_year = int(gql_user.get("createdAt", str(now.year))[:4])
        all_time_gql = fetch_all_time_commits_graphql(created_year, now.year)
        total_commits = max(all_time_gql or 0, summed_repo_commits)
    else:
        data_source = "REST fallback"
        cal_metrics = fallback_commit_dates_from_repos(repos, now)
        commits_this_year = cal_metrics["commits_this_year"]
        total_commits = summed_repo_commits
        total_prs = 0
        total_issues = 0

    stats = {
        "updated_at": now.strftime("%Y-%m-%d %H:%M UTC"),
        "year": now.year,
        "month_label": now.strftime("%b %Y"),
        "data_source": data_source,
        "total_commits": total_commits,
        "commits_this_year": commits_this_year,
        "commits_this_month": cal_metrics["commits_this_month"],
        "commits_this_week": cal_metrics["commits_this_week"],
        "commits_today": cal_metrics["commits_today"],
        "current_streak": cal_metrics["current_streak"],
        "longest_streak": cal_metrics["longest_streak"],
        "active_days": cal_metrics["active_days"],
        "most_active_day": cal_metrics["most_active_day"],
        "owned_repos": len(owned_non_fork),
        "total_repos": len(repos),
        "total_stars": total_stars,
        "total_forks": total_forks,
        "total_prs": total_prs,
        "total_issues": total_issues,
        "followers": int(profile.get("followers", 0)),
        "following": int(profile.get("following", 0)),
    }

    print("Generating SVG charts...")
    generate_summary_card(stats, ASSETS_DIR / "summary_card.svg")
    generate_languages_pie(dict(file_lang_counts), dict(repo_lang_counts), ASSETS_DIR / "languages_pie.svg")
    generate_top_repos_chart(repo_commits, ASSETS_DIR / "top_repos.svg")
    generate_monthly_commits_chart(cal_metrics["monthly"], ASSETS_DIR / "monthly_commits.svg")

    print("Updating README.md...")
    update_readme(build_readme_block(stats, repo_commits))
    print("Done! All analytics charts saved to ./assets/.")


if __name__ == "__main__":
    main()
