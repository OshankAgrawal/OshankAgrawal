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

# ---------------------------------------------------------------------------
# Configuration & Theme (matches Tokyo Night dark aesthetic)
# ---------------------------------------------------------------------------
USERNAME = os.getenv("GITHUB_USERNAME", "OshankAgrawal").strip()
TOKEN = os.getenv("GITHUB_TOKEN", "").strip()

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
README_PATH = ROOT / "README.md"

BG_COLOR = "#1a1b26"
CARD_COLOR = "#24283b"
BORDER_COLOR = "#3b4261"
TEXT_COLOR = "#c0caf5"
MUTED_COLOR = "#9aa5ce"
ACCENT_BLUE = "#7aa2f7"
ACCENT_CYAN = "#7dcfff"
ACCENT_GREEN = "#9ece6a"
ACCENT_PURPLE = "#bb9af7"
ACCENT_ORANGE = "#ff9e64"

LANGUAGE_COLORS = {
    "Python": "#3572A5",
    "JavaScript": "#f1e05a",
    "TypeScript": "#3178c6",
    "Java": "#b07219",
    "C++": "#f34b7d",
    "C": "#555555",
    "HTML": "#e34c26",
    "CSS": "#563d7c",
    "Jupyter Notebook": "#DA5B0B",
    "Shell": "#89e051",
    "Dockerfile": "#384d54",
    "SQL": "#e38c00",
    "EJS": "#a91e50",
    "Go": "#00ADD8",
    "Rust": "#dea584",
    "Other": "#7f849c",
}
FALLBACK_PALETTE = [
    "#7aa2f7", "#bb9af7", "#7dcfff", "#9ece6a",
    "#ff9e64", "#f7768e", "#e0af68", "#2ac3de",
]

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


def fetch_repo_languages(repo_full_name: str) -> dict[str, int]:
    try:
        return rest_get(f"{REST_BASE}/repos/{repo_full_name}/languages").json()
    except requests.RequestException:
        return {}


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
    """Create a crisp dark-themed SVG dashboard card with key profile metrics."""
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

    width, height = 860, 320
    cols = 4
    card_w, card_h = 196, 66
    gap_x, gap_y = 14, 14
    start_x, start_y = 18, 62

    tiles_svg = []
    for idx, (label, value, color) in enumerate(items):
        r = idx // cols
        c = idx % cols
        x = start_x + c * (card_w + gap_x)
        y = start_y + r * (card_h + gap_y)
        tiles_svg.append(
            f'<rect x="{x}" y="{y}" width="{card_w}" height="{card_h}" rx="8" '
            f'fill="{CARD_COLOR}" stroke="{BORDER_COLOR}" stroke-width="1"/>'
            f'<rect x="{x}" y="{y}" width="4" height="{card_h}" rx="2" fill="{color}"/>'
            f'<text x="{x + 14}" y="{y + 24}" fill="{MUTED_COLOR}" font-size="11.5" '
            f'font-family="Segoe UI, Arial, sans-serif">{escape(label)}</text>'
            f'<text x="{x + 14}" y="{y + 49}" fill="{TEXT_COLOR}" font-size="19" font-weight="700" '
            f'font-family="Segoe UI, Arial, sans-serif">{escape(value)}</text>'
        )

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" aria-label="GitHub Analytics Summary">
  <rect width="{width}" height="{height}" rx="12" fill="{BG_COLOR}" stroke="{BORDER_COLOR}" stroke-width="1.5"/>
  <text x="20" y="34" fill="{ACCENT_BLUE}" font-size="18" font-weight="700" font-family="Segoe UI, Arial, sans-serif">
    {escape(USERNAME)} · GitHub Analytics Overview
  </text>
  <text x="{width - 20}" y="34" text-anchor="end" fill="{MUTED_COLOR}" font-size="11" font-family="Segoe UI, Arial, sans-serif">
    Updated: {updated}
  </text>
  {"".join(tiles_svg)}
  <text x="20" y="{height - 14}" fill="{MUTED_COLOR}" font-size="10.5" font-family="Segoe UI, Arial, sans-serif">
    Source: GitHub API ({escape(stats["data_source"])}) · Stars/Forks/Languages aggregated across non-fork owned repositories
  </text>
</svg>
"""
    out_path.write_text(svg, encoding="utf-8")


def generate_languages_pie(lang_bytes: dict[str, int], out_path: Path) -> None:
    """Create a dark-themed donut/pie chart of language byte ratios."""
    fig, ax = plt.subplots(figsize=(8.6, 4.4), facecolor=BG_COLOR)
    ax.set_facecolor(BG_COLOR)

    total = sum(lang_bytes.values())
    if total == 0:
        ax.text(0.5, 0.5, "No language data available", ha="center", va="center", color=TEXT_COLOR, fontsize=14)
        ax.axis("off")
        fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.2)
        plt.close(fig)
        return

    sorted_langs = sorted(lang_bytes.items(), key=lambda x: x[1], reverse=True)
    top_langs = sorted_langs[:7]
    other_bytes = sum(v for _, v in sorted_langs[7:])
    if other_bytes > 0:
        top_langs.append(("Other", other_bytes))

    labels = [name for name, _ in top_langs]
    sizes = [val for _, val in top_langs]
    colors = [
        LANGUAGE_COLORS.get(name, FALLBACK_PALETTE[i % len(FALLBACK_PALETTE)])
        for i, name in enumerate(labels)
    ]

    wedges, _ = ax.pie(
        sizes,
        colors=colors,
        startangle=140,
        wedgeprops={"width": 0.44, "edgecolor": BG_COLOR, "linewidth": 2},
    )
    ax.text(0, 0.06, "Languages", ha="center", va="center", color=TEXT_COLOR, fontsize=13, fontweight="bold")
    ax.text(0, -0.10, f"{len(sorted_langs)} total", ha="center", va="center", color=MUTED_COLOR, fontsize=10)

    legend_labels = [f"{name}  —  {val / total * 100:.1f}%" for name, val in top_langs]
    legend = ax.legend(
        wedges,
        legend_labels,
        title="Breakdown (by code bytes)",
        loc="center left",
        bbox_to_anchor=(1.02, 0.5),
        frameon=True,
        facecolor=CARD_COLOR,
        edgecolor=BORDER_COLOR,
        labelcolor=TEXT_COLOR,
        fontsize=10.5,
    )
    legend.get_title().set_color(ACCENT_BLUE)
    legend.get_title().set_fontweight("bold")

    ax.set_title(
        "Programming Language Ratio",
        color=ACCENT_BLUE,
        fontsize=15,
        fontweight="bold",
        pad=14,
    )

    fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)


def generate_top_repos_chart(repo_commits: list[dict[str, Any]], out_path: Path) -> None:
    """Create a horizontal bar chart of top 10 repositories by commit count."""
    top = [r for r in repo_commits if r["commits"] > 0][:10]
    fig, ax = plt.subplots(figsize=(8.6, max(3.6, 0.48 * len(top) + 1.4)), facecolor=BG_COLOR)
    ax.set_facecolor(BG_COLOR)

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

    bars = ax.barh(names, counts, color=bar_colors, edgecolor=BORDER_COLOR, linewidth=0.8, height=0.62)
    max_count = max(counts)

    for bar, count in zip(bars, counts):
        ax.text(
            bar.get_width() + max_count * 0.015,
            bar.get_y() + bar.get_height() / 2,
            f"{count:,}",
            va="center",
            ha="left",
            color=TEXT_COLOR,
            fontsize=10,
            fontweight="bold",
        )

    ax.set_xlim(0, max_count * 1.16)
    ax.set_title("Top Repositories by Number of Commits", color=ACCENT_BLUE, fontsize=15, fontweight="bold", pad=14)
    ax.set_xlabel("Commits (default branch)", color=MUTED_COLOR, fontsize=10.5)
    ax.tick_params(axis="x", colors=MUTED_COLOR, labelsize=9.5)
    ax.tick_params(axis="y", colors=TEXT_COLOR, labelsize=10)
    ax.grid(axis="x", linestyle="--", alpha=0.25, color=BORDER_COLOR)
    ax.set_axisbelow(True)

    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    for spine in ("left", "bottom"):
        ax.spines[spine].set_color(BORDER_COLOR)

    fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)


def generate_monthly_commits_chart(monthly: dict[str, int], out_path: Path) -> None:
    """Create a bar chart of monthly commit contributions over the last 12 months."""
    fig, ax = plt.subplots(figsize=(8.6, 3.6), facecolor=BG_COLOR)
    ax.set_facecolor(BG_COLOR)

    if not monthly:
        ax.text(0.5, 0.5, "No monthly activity data available", ha="center", va="center", color=TEXT_COLOR, fontsize=14)
        ax.axis("off")
        fig.savefig(out_path, format="svg", facecolor=BG_COLOR, bbox_inches="tight", pad_inches=0.2)
        plt.close(fig)
        return

    labels = [datetime.strptime(m, "%Y-%m").strftime("%b '%y") for m in monthly.keys()]
    values = list(monthly.values())
    max_val = max(values) if values else 1

    bars = ax.bar(labels, values, color=ACCENT_CYAN, edgecolor=BORDER_COLOR, linewidth=0.8, width=0.62)
    for bar, val in zip(bars, values):
        if val > 0:
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                bar.get_height() + max(max_val * 0.02, 0.5),
                f"{val:,}",
                ha="center",
                va="bottom",
                color=TEXT_COLOR,
                fontsize=9,
                fontweight="bold",
            )

    ax.set_ylim(0, max(max_val * 1.22, 5))
    ax.set_title("Monthly Commit Activity (Last 12 Months)", color=ACCENT_BLUE, fontsize=15, fontweight="bold", pad=14)
    ax.set_ylabel("Commits / Contributions", color=MUTED_COLOR, fontsize=10.5)
    ax.tick_params(axis="x", colors=TEXT_COLOR, labelsize=9, rotation=25)
    ax.tick_params(axis="y", colors=MUTED_COLOR, labelsize=9.5)
    ax.grid(axis="y", linestyle="--", alpha=0.25, color=BORDER_COLOR)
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

    # Languages + per-repo commit counts
    lang_bytes: dict[str, int] = defaultdict(int)
    repo_commits: list[dict[str, Any]] = []
    total_stars = 0
    total_forks = 0

    for repo in owned_non_fork:
        full_name = repo["full_name"]
        default_branch = repo.get("default_branch") or "main"
        total_stars += int(repo.get("stargazers_count", 0))
        total_forks += int(repo.get("forks_count", 0))

        for lang, n_bytes in fetch_repo_languages(full_name).items():
            lang_bytes[lang] += int(n_bytes)

        commit_count = fetch_repo_commit_count(full_name, default_branch)
        repo_commits.append(
            {
                "name": repo["name"],
                "url": repo["html_url"],
                "language": repo.get("language") or "Other",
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
    generate_languages_pie(dict(lang_bytes), ASSETS_DIR / "languages_pie.svg")
    generate_top_repos_chart(repo_commits, ASSETS_DIR / "top_repos.svg")
    generate_monthly_commits_chart(cal_metrics["monthly"], ASSETS_DIR / "monthly_commits.svg")

    print("Updating README.md...")
    update_readme(build_readme_block(stats, repo_commits))
    print("Done! All analytics charts saved to ./assets/.")


if __name__ == "__main__":
    main()
