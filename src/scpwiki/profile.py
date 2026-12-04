"""Site profiles: everything branch-specific, kept out of the crawler logic.

The chunked crawl mechanism itself is generic (docs/design.md §2.4); all the SCP
knowledge lives here, so the FR and CN branches are new entries rather than new
code.
"""

import re
from dataclasses import dataclass, field

# Offset pages are the one thing enumeration cannot see (confirmed: zero of the
# 25,513 enumerated EN URLs contain "/offset/"), so they are the *only* thing link
# following is allowed to discover. Because this regex matches nothing else, a high
# `depth` is spent exclusively walking offset chains and can never fan out across
# the wiki -- which is what made every previous depth setting either truncate the
# chains or explode.
OFFSET_PATH = r"/[^/]+/offset/[1-9][0-9]*/?$"

# Ad, consent and tracking hosts measured in the Phase 1 ZIM, where they were
# 21.2% of all bytes (srv.scalibur.io alone 12.9%). zimit's image already appends
# hosts.anudeep.me's adservers list to /etc/hosts, and that ran -- none of these
# are on it, so they need blocking explicitly. The nitropay entries were already
# named on zim-requests#402 in 2022 and still get through.
#
# Deliberately NOT here: d3g0gp89917ko0.cloudfront.net, which serves Wikidot's own
# common--theme CSS and only looks like a CDN tracker.
BLOCK_HOSTS = [
    "scalibur.io",
    "confiant-integrations.net",
    "geoedge.be",
    "nitropay.com",
    "nitrocnct.com",
    "nit.ro",
    "btloader.com",
    "ad-delivery.net",
    "doubleclick.net",
    "inmobi.com",
    "adnxs.com",
    "amazon-adsystem.com",
    "casalemedia.com",
    "criteo.com",
    "pubmatic.com",
    "rubiconproject.com",
    "sharethrough.com",
    "openx.net",
    "3lift.com",
    "smartadserver.com",
]

COMMON_EXCLUDES = [
    r"/offset/0/?$",          # identical to the base page
    # Anchored on the right: a bare "/forum" would also swallow legitimate pages
    # such as /forum-guide. Wikidot's own forum URLs are /forum/t-123/... and
    # /forum:start.
    r"/forum(/|:|$)",         # JS-paginated and enormous; its own ZIM (Q5)
    r"/(system|auth|admin|random|search):",
    r"/(printer--friendly|norender|code|source|tags|edit)(/|$)",
]


@dataclass(frozen=True)
class Profile:
    name: str
    # The ZIM name, e.g. "scp-wiki_en_all". Doubles as the S3 key namespace: the
    # bucket is shared across every zimit run, so a generic prefix like
    # "chunks/en/" would collide with unrelated recipes.
    zim_name: str
    canonical_host: str
    # Hosts serving the same wiki. scpwiki.com answers 200 directly rather than
    # redirecting, and scp-4558's own offset link points at http://www.scp-wiki.net,
    # which is why a canonical-host-only scope dropped those chains.
    alias_hosts: tuple[str, ...]
    # Wikidot serves each wiki's uploads from its own `<name>.wdfiles.com`. Stated
    # explicitly rather than derived from canonical_host, so a branch whose file
    # store does not follow the pattern is a one-line profile change.
    filestore_host: str
    zim_lang: str
    title: str
    description: str
    favicon: str
    excludes: list[str] = field(default_factory=lambda: list(COMMON_EXCLUDES))

    block_hosts: list[str] = field(default_factory=lambda: list(BLOCK_HOSTS))

    def foreign_filestore_rule(self) -> dict[str, str]:
        """Block every `*.wdfiles.com` except this branch's own file store.

        Wikidot gives each wiki a `<name>.wdfiles.com` host, so draft wikis and
        other language branches leak in through embedded files: the 2026-03 EN ZIM
        carried 1.77 GiB of scp-sandbox-3 and 700 MiB of fondationscp. Phase 2
        still picked up scp-sandbox-3 and kaktuskontainer, and a 1,000-page sample
        will find more, so this is a negative lookahead rather than a list of
        names.

        Trade-off to review on the Phase 3 result: a page that legitimately embeds
        an image from another branch will lose it.
        """
        own = re.escape(self.filestore_host)
        return {
            "url": rf"^https?://(?!{own})[^/]+\.wdfiles\.com/",
            "type": "block",
        }

    def block_rules(self) -> list[dict[str, str]]:
        """browsertrix blockRules that drop ad/consent/tracking requests.

        Matched on the host portion only, anchored so that a blocked suffix cannot
        accidentally match an unrelated host that merely contains it.
        """
        hosts = "|".join(h.replace(".", r"\.") for h in self.block_hosts)
        return [
            {"url": rf"^https?://([^/]+\.)?({hosts})(:\d+)?/", "type": "block"},
            self.foreign_filestore_rule(),
        ]

    @property
    def all_hosts(self) -> tuple[str, ...]:
        return (self.canonical_host, *self.alias_hosts)

    def host_alternation(self) -> str:
        return "|".join(host.replace(".", r"\.") for host in self.all_hosts)

    def offset_include(self, slugs: list[str] | None = None) -> str:
        """Regex matching the offset pages we want link-following to reach.

        Given `slugs`, it matches only *those* pages' offsets. Without them it
        matches any page's, which pulled in the offset chains of pages that were
        never seeded: 59 of 78 chains in the 1,000-page Phase 3 ZIM had no base
        page, one starting at offset 4. Those are pages nobody asked for, their
        navigation dangles, and they were most of the 3-5x gap between a chunk's
        seed count and what it actually crawled.

        Restricting to the chunk's own slugs also makes a chunk's work bounded by
        its seed list, which "pages per chunk" otherwise is not.
        """
        if slugs:
            pages = "|".join(re.escape(slug) for slug in sorted(set(slugs)))
            path = rf"/({pages})/offset/[1-9][0-9]*/?$"
        else:
            path = OFFSET_PATH
        return rf"^https?://({self.host_alternation()}){path}"

    def seed_url(self, slug: str) -> str:
        return f"https://{self.canonical_host}/{slug}"


EN = Profile(
    name="en",
    zim_name="scp-wiki_en_all",
    canonical_host="scp-wiki.wikidot.com",
    # scp-wiki.net (apex, no www) does not resolve, so it is deliberately absent.
    alias_hosts=("scpwiki.com", "www.scpwiki.com", "www.scp-wiki.net"),
    filestore_host="scp-wiki.wdfiles.com",
    zim_lang="eng",
    title="SCP Foundation",
    description=(
        "A collaborative creative writing project about the fictional SCP Foundation"
    ),
    favicon="https://scp-wiki.wikidot.com/local--favicon/favicon.gif",
)

PROFILES = {profile.name: profile for profile in (EN,)}

# Phase 1 test set: one page per failure mode measured on the live site, plus a
# plain article as a control and a tale for template coverage. See
# docs/design.md §5 Phase 1.
PHASE1_SLUGS = [
    "scp-173",                            # control: no ListPages at all
    "scp-2998",                           # long offset chain, relative link form
    "scp-9003",                           # offset link, absolute canonical host
    "scp-4558",                           # offset link on alias host over http
    "scp-6000",                           # two offsets linked from the base page
    "scp-9001",                           # 196 KB, 5 iframes, offset chain
    "scp-001",                            # multi-proposal hub
    "scp-3999",                           # heavy custom CSS/JS theming
    "scp-series",                         # ListPages index page
    "we-need-to-talk-about-fifty-five",   # tale: different template
]
