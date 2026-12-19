"""Source collectors for the Monday Briefing SDK."""

from monday_briefing.collectors.github_releases import GitHubReleasesCollector
from monday_briefing.collectors.nvd_cve import NVDCVECollector
from monday_briefing.collectors.rss import FeedSpec, RSSCollector

__all__ = [
    "FeedSpec",
    "GitHubReleasesCollector",
    "NVDCVECollector",
    "RSSCollector",
]
