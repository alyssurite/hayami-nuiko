"""Twitter module"""

import dataclasses
import datetime
import os
import re

from typing import Any, Optional
from urllib.parse import urljoin, urlsplit, urlunsplit

# download from any network now
import gallery_dl

# parse json
import msgspec

# logging
import structlog

# json-serializable dataclasses
from dataclasses_json import dataclass_json

# parse datetime
from dateutil.parser import parse

# link dictionary
from yaminui.api import LINKS

# import ArtWorkMedia
from yaminui.api.namedtuples import ArtWorkMedia, TweetContent

# escape markdown
from yaminui.bot import unescape_html

# fake headers
from yaminui.extra import FAKE_HEADERS

# get file size, send requests
from yaminui.extra.helpers import get_file_size, make_request

# env variables
from yaminui.extra.settings import bot_settings

# get logger
log: structlog.BoundLogger = structlog.get_logger(__name__)

# twitter image sizes, the best first (same order as in api.py)
QUALITY = ("orig", "4096x4096", "large", "medium", "small")

# twitter dictionary
TWI = LINKS["twitter"]

# max video size in bytes (~50 MiB)
MAX_VIDEO_SIZE = 50 << 20

# shortened twitter link
TCO_RE = re.compile(r"https?://t\.co/\w+")

# x.com link (also www. and mobile.), but not x.company.com or x.com.evil.com
XCOM_RE = re.compile(
    r"(?P<scheme>https?://)(?:(?:www|mobile)\.)?x\.com(?!\.?[\w-])",
    re.IGNORECASE,
)

# any url inside a text; ASCII only, so it stops at Japanese quotes/brackets
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")

# punctuation that is much more likely to belong to the sentence than to a url
URL_TRAILING_PUNCTUATION = ".,;:!?'"

# hosts of twitter links (x.com ones are turned into twitter.com later)
TWITTER_HOSTS = frozenset(
    f"{prefix}{domain}"
    for prefix in ("", "www.", "mobile.")
    for domain in ("twitter.com", "x.com")
)

# /user/status/123, /i/status/123, /i/web/status/123 (+ /photo/1 and the like)
STATUS_PATH_RE = re.compile(
    r"^/(?:i/web|[^/]+)/status/(?P<id>\d+)(?P<rest>(?:/[^/]+)*)/?$"
)

# youtube hosts and the query keys that are only tracking
YOUTUBE_HOSTS = frozenset(
    {"youtu.be", "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}
)
YOUTUBE_TRACKING_KEYS = frozenset({"si"})


@dataclass_json
@dataclasses.dataclass
class TextLink:
    text: Optional[str]
    url: str
    tcourl: Optional[str]
    indices: tuple[int, int]
    # link to the tweet's own attachment (pic.x.com/...): it must be removed
    # from the text instead of being expanded
    media: bool = False


class Medium:
    pass


@dataclass_json
@dataclasses.dataclass
class Photo(Medium):
    previewUrl: str
    fullUrl: str
    kind: str = "Photo"
    altText: str = ""


@dataclass_json
@dataclasses.dataclass
class VideoVariant:
    url: str
    contentType: Optional[str]
    bitrate: Optional[int]


@dataclass_json
@dataclasses.dataclass
class Video(Medium):
    thumbnailUrl: str
    variants: list[VideoVariant]
    kind: str = "Video"
    duration: Optional[float] = None
    views: Optional[int] = None
    altText: str = ""


@dataclass_json
@dataclasses.dataclass
class Gif(Medium):
    thumbnailUrl: str
    variants: list[VideoVariant]
    kind: str = "Gif"
    altText: str = ""


@dataclass_json
@dataclasses.dataclass
class User:
    username: str
    id: int
    displayname: Optional[str] = None

    @property
    def url(self) -> str:
        return f"https://twitter.com/{self.username}"

    def __str__(self) -> str:
        return self.url


@dataclass_json
@dataclasses.dataclass
class Tweet:
    url: str
    date: datetime.datetime
    rawContent: str
    renderedContent: str
    id: int
    user: Optional[User]
    replyCount: int
    retweetCount: int
    likeCount: int
    quoteCount: int
    conversationId: int
    lang: str
    links: Optional[list[TextLink]] = None
    media: Optional[list[Photo | Video | Gif]] = None
    quotedTweet: Optional["Tweet"] = None

    def __str__(self) -> str:
        return self.url


def _parse_json_payload(raw_content: bytes, source: str) -> Optional[dict[str, Any]]:
    """Safely decodes a JSON response payload."""
    try:
        parsed = msgspec.json.decode(raw_content)
    except msgspec.DecodeError:
        log.warning("Failed to decode JSON response", source=source, raw=raw_content)
        return None

    if not isinstance(parsed, dict) or not parsed:
        log.warning("Empty or non-object JSON payload", source=source)
        return None

    return parsed


def _parse_timestamp(value: Any) -> datetime.datetime:
    """Parses ISO/Twitter date strings or Unix timestamps into an aware datetime.

    Naive dates are UTC, the same way api.py treats them.
    """
    if isinstance(value, (int, float)):
        value = datetime.datetime.fromtimestamp(value, datetime.timezone.utc)
    elif not isinstance(value, datetime.datetime):
        value = parse(str(value))
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return value


def _build_media_list(media_items: list[dict[str, Any]]) -> list[Photo | Video | Gif]:
    """Builds typed media objects without mutating input dictionaries."""
    media: list[Photo | Video | Gif] = []
    for item in media_items:
        kind = item.get("kind") or item.get("type")
        if kind in ("Photo", "photo"):
            media.append(
                Photo(
                    previewUrl=item.get("previewUrl") or item["media_url_https"],
                    fullUrl=item.get("fullUrl") or item["media_url_https"],
                    altText=item.get("altText", ""),
                )
            )
        elif kind in ("Video", "Gif", "video", "animated_gif"):
            video_info = item.get("video_info") or {}
            raw_variants = item.get("variants") or video_info.get("variants") or []
            variants = [
                VideoVariant(
                    url=v["url"],
                    contentType=v.get("contentType") or v.get("content_type"),
                    bitrate=v.get("bitrate"),
                )
                for v in raw_variants
            ]
            duration_sec = item.get("duration")
            if duration_sec is None and "duration_millis" in video_info:
                duration_sec = (video_info.get("duration_millis") or 0) / 1000

            thumb = item.get("thumbnailUrl") or item.get("media_url_https", "")
            if kind in ("Gif", "animated_gif"):
                media.append(
                    Gif(
                        thumbnailUrl=thumb,
                        variants=variants,
                        altText=item.get("altText", ""),
                    )
                )
            else:
                media.append(
                    Video(
                        thumbnailUrl=thumb,
                        variants=variants,
                        duration=duration_sec,
                        views=item.get("views"),
                        altText=item.get("altText", ""),
                    )
                )
    return media


def _build_links(raw_links: Optional[list[dict[str, Any]]]) -> Optional[list[TextLink]]:
    """Normalizes links from api.py's /get_tweet payload.

    Those are already TextLink dictionaries: "url" is the expanded link and
    "tcourl" is the short one. Raw twitter entities are different ("url" is the
    t.co link, "expanded_url" is the real one), use `_entity_links` for them.
    """
    if not raw_links:
        return None
    normalized: list[TextLink] = []
    for link in raw_links:
        if "tcourl" not in link:
            # an item of a raw entity list, don't mistake t.co for the real url
            normalized.extend(_entity_links({"urls": [link]}))
            continue
        indices = link.get("indices") or (0, 0)
        normalized.append(
            TextLink(
                text=link.get("text") or link.get("display_url"),
                url=link.get("url") or link.get("expanded_url") or "",
                tcourl=link.get("tcourl"),
                indices=(int(indices[0]), int(indices[1])),
                media=bool(link.get("media", False)),
            )
        )
    return normalized or None


def _entity_links(entities: dict[str, Any]) -> list[TextLink]:
    """Collects links from raw twitter entities: both "urls" and "media".

    Media links must be collected too, otherwise the t.co link to the tweet's
    own attachment stays in the text when the tweet also has a regular link.
    """
    links: list[TextLink] = []
    for key, is_media in (("urls", False), ("media", True)):
        for entity in entities.get(key) or []:
            if not entity.get("url"):
                continue
            indices = entity.get("indices") or (0, 0)
            links.append(
                TextLink(
                    text=entity.get("display_url"),
                    url=entity.get("expanded_url") or entity["url"],
                    tcourl=entity["url"],
                    indices=(int(indices[0]), int(indices[1])),
                    media=is_media,
                )
            )
    links.sort(key=lambda link: link.indices)
    return links


def _build_tweet_from_bot_payload(payload: dict[str, Any]) -> Optional[Tweet]:
    """Constructs a Tweet from the JSON payload returned by api.py's /get_tweet."""
    media_info = payload.get("media")
    if not media_info:
        log.warning("Bot API response contained no media.")
        return None

    user_info = payload.get("user")
    user = (
        User(
            username=user_info["username"],
            id=int(user_info["id"]),
            displayname=user_info.get("displayname"),
        )
        if user_info
        else None
    )

    quote: Optional[Tweet] = None
    if quote_info := payload.get("quotedTweet"):
        q_user_info = quote_info.get("user")
        q_user = (
            User(
                username=q_user_info["username"],
                id=int(q_user_info["id"]),
                displayname=q_user_info.get("displayname"),
            )
            if q_user_info
            else None
        )
        quote = Tweet(
            url=quote_info["url"],
            date=_parse_timestamp(quote_info["date"]),
            rawContent=quote_info["rawContent"],
            renderedContent=quote_info.get("renderedContent", quote_info["rawContent"]),
            id=int(quote_info["id"]),
            user=q_user,
            replyCount=int(quote_info.get("replyCount", 0)),
            retweetCount=int(quote_info.get("retweetCount", 0)),
            likeCount=int(quote_info.get("likeCount", 0)),
            quoteCount=int(quote_info.get("quoteCount", 0)),
            conversationId=int(quote_info.get("conversationId", quote_info["id"])),
            lang=quote_info.get("lang", "und"),
            links=_build_links(quote_info.get("links")),
        )

    return Tweet(
        url=payload["url"],
        date=_parse_timestamp(payload["date"]),
        rawContent=payload["rawContent"],
        renderedContent=payload.get("renderedContent", payload["rawContent"]),
        id=int(payload["id"]),
        user=user,
        replyCount=int(payload.get("replyCount", 0)),
        retweetCount=int(payload.get("retweetCount", 0)),
        likeCount=int(payload.get("likeCount", 0)),
        quoteCount=int(payload.get("quoteCount", 0)),
        conversationId=int(payload.get("conversationId", payload["id"])),
        lang=payload.get("lang", "und"),
        links=_build_links(payload.get("links")),
        media=_build_media_list(media_info),
        quotedTweet=quote,
    )


async def get_from_secret_api(tweet_id: int) -> Optional[Tweet]:
    """Requests tweet data from the bot service exposing api.py's /get_tweet endpoint."""
    base_url = (bot_settings.secret_api_url or "").strip()
    if not base_url or not bot_settings.secret_api_key:
        return None

    endpoint = (
        base_url
        if base_url.rstrip("/").endswith("/get_tweet")
        else urljoin(f"{base_url.rstrip('/')}/", "get_tweet")
    )

    response = await make_request(
        url=endpoint,
        method="POST",
        params={
            "api_key": bot_settings.secret_api_key,
            "tweet_id": tweet_id,
        },
        timeout=60,
    )
    if not response or response.is_error:
        return None

    tweet_info = _parse_json_payload(response.content, source="bot_get_tweet")
    if not tweet_info:
        return None

    if tweet_info.get("status") == "failed":
        log.warning("Bot /get_tweet rejected request", info=tweet_info.get("info"))
        return None

    return _build_tweet_from_bot_payload(tweet_info)


async def get_from_twimg_api(tweet_id: int) -> Optional[Tweet]:
    """Fetches tweet data from Twitter's syndication endpoint."""
    response = await make_request(
        url="https://cdn.syndication.twimg.com/tweet-result",
        method="GET",
        headers={
            **FAKE_HEADERS,
            "Accept-Encoding": "gzip, deflate, br",
            "Origin": "https://platform.twitter.com",
            "Referer": "https://platform.twitter.com/",
        },
        params={
            "id": str(tweet_id),
            "lang": "en",
            "token": "ghostery",
        },
    )
    if not response or response.is_error:
        return None

    tweet_info = _parse_json_payload(response.content, source="twimg_syndication")
    if not tweet_info:
        return None

    if tomb := tweet_info.get("tombstone"):
        error_text = (tomb.get("text") or {}).get("text", "")
        if error_text.startswith("Age-restricted"):
            log.warning("Age-restricted content.", tweet_id=tweet_id)
        else:
            log.warning("Dead tweet.", tweet_id=tweet_id)
        return None

    if tweet_info.get("note_tweet"):
        # the syndication text of a long tweet is cut, let another source do it
        log.warning("Note tweet.", tweet_id=tweet_id)
        return None

    user_data = tweet_info.get("user")
    if not user_data:
        log.warning("Scraping failed: missing user.", tweet_id=tweet_id)
        return None

    media_info = tweet_info.get("mediaDetails")
    if not media_info:
        log.warning("No media tweet.", tweet_id=tweet_id)
        return None

    quote_info: Optional[Tweet] = None
    if quote := tweet_info.get("quoted_tweet"):
        q_user = quote.get("user") or {}
        quote_info = Tweet(
            url=TWI["link"].format(
                id=quote["id_str"],
                author=q_user.get("screen_name", "i"),
            ),
            date=_parse_timestamp(quote["created_at"]),
            rawContent=quote["text"],
            renderedContent=quote["text"],
            id=int(quote["id_str"]),
            user=(
                User(
                    username=q_user["screen_name"],
                    id=int(q_user["id_str"]),
                    displayname=q_user.get("name"),
                )
                if q_user.get("screen_name")
                else None
            ),
            replyCount=0,
            retweetCount=0,
            likeCount=0,
            quoteCount=0,
            conversationId=int(quote["id_str"]),
            lang=quote.get("lang", "und"),
        )

    return Tweet(
        url=TWI["link"].format(
            id=tweet_info["id_str"],
            author=user_data["screen_name"],
        ),
        date=_parse_timestamp(tweet_info["created_at"]),
        rawContent=tweet_info["text"],
        renderedContent=tweet_info["text"],
        id=int(tweet_info["id_str"]),
        user=User(
            username=user_data["screen_name"],
            id=int(user_data["id_str"]),
            displayname=user_data.get("name"),
        ),
        replyCount=int(tweet_info.get("reply_count") or 0),
        retweetCount=int(tweet_info.get("retweet_count") or 0),
        likeCount=int(tweet_info.get("favorite_count") or 0),
        quoteCount=0,
        conversationId=int(tweet_info["id_str"]),
        lang=tweet_info.get("lang", "und"),
        links=_entity_links(tweet_info.get("entities") or {}) or None,
        quotedTweet=quote_info,
        media=_build_media_list(media_info),
    )


def configure_gallery_dl_twitter(
    tw_token: Optional[str], tw_cookie: Optional[str]
) -> None:
    """Applies gallery_dl configuration for Twitter/X before creating extractors."""
    gallery_dl.config.set(("extractor", "twitter"), "browser", "firefox:linux")
    gallery_dl.config.set(("extractor", "twitter"), "csrf", "cookies")

    cookies: dict[str, str] = {}
    if tw_token:
        cookies["auth_token"] = tw_token
    if tw_cookie:
        cookies["ct0"] = tw_cookie

    if cookies:
        gallery_dl.config.set(("extractor", "twitter"), "cookies", cookies)


configure_gallery_dl_twitter(bot_settings.tw_token, bot_settings.tw_cookie)


def _apply_twitter_cookies(
    extractor, tw_token: Optional[str], tw_cookie: Optional[str]
) -> None:
    """Ensures auth_token and ct0 are present in extractor.cookies for cookies_domain."""
    domain = getattr(extractor, "cookies_domain", ".x.com") or ".x.com"
    jar = extractor.cookies

    cookie_pairs = {
        "auth_token": tw_token,
        "ct0": tw_cookie,
    }
    for name, value in cookie_pairs.items():
        if value:
            jar.set(name, value, domain=domain, path="/")


async def get_info_from_twitter_graphql(tweet_id: int) -> Optional[list[dict[str, Any]]]:
    """Extracts raw tweet items using gallery_dl's properly initialized extractor."""
    url = f"https://x.com/i/web/status/{tweet_id}"
    try:
        data_job = gallery_dl.job.DataJob(url, file=os.devnull)
        extractor = data_job.extractor
        if extractor is None:
            log.warning("Twitter GraphQL: No extractor found for URL.", tweet_id=tweet_id)
            return None

        # Initializes cookies, cookies_domain, session, and API client cleanly
        extractor.initialize()

        items = list(extractor.tweets())
        if items:
            return items

        log.warning("Twitter GraphQL: No data returned.", tweet_id=tweet_id)
    except gallery_dl.exception.StopExtraction:
        log.warning("Twitter GraphQL: Extraction stopped.", tweet_id=tweet_id)
    except Exception as ex:
        log.warning(
            "Twitter GraphQL: Exception occurred.",
            tweet_id=tweet_id,
            error=str(ex),
        )
    return None


def _extract_graphql_user(
    user_result: Optional[dict[str, Any]], fallback_id: Any = 0
) -> Optional[User]:
    """Extracts a User from a GraphQL user_results.result object."""
    if not isinstance(user_result, dict):
        return None

    user_core = user_result.get("core") or {}
    user_legacy = user_result.get("legacy") or {}

    username = user_core.get("screen_name") or user_legacy.get("screen_name")
    if not username:
        return None

    raw_id = user_result.get("rest_id") or fallback_id or 0
    displayname = user_core.get("name") or user_legacy.get("name")

    return User(
        username=username,
        id=int(raw_id),
        displayname=displayname,
    )


def _select_graphql_tweet(api_data: list[Any], tweet_id: int) -> Optional[dict[str, Any]]:
    """Selects the primary tweet dictionary matching tweet_id from GraphQL output."""
    target_id = str(tweet_id)
    dict_items = [item for item in api_data if isinstance(item, dict)]
    if not dict_items:
        return None

    for item in dict_items:
        rest_id = str(
            item.get("rest_id") or (item.get("legacy") or {}).get("id_str") or ""
        )
        if rest_id == target_id and item.get("legacy"):
            return item

    for item in dict_items:
        if item.get("legacy"):
            return item

    return dict_items[0]


async def get_from_twitter_api(tweet_id: int) -> Optional[Tweet]:
    """Gets tweet info via gallery_dl's Twitter GraphQL extractor."""
    api_data = await get_info_from_twitter_graphql(tweet_id)
    if not api_data:
        return None

    data = _select_graphql_tweet(api_data, tweet_id)
    if not data:
        log.warning("Scraping failed: unexpected GraphQL payload.", tweet_id=tweet_id)
        return None

    tweet_info = data.get("legacy")
    if not isinstance(tweet_info, dict):
        log.warning("Scraping failed: missing legacy block.", tweet_id=tweet_id)
        return None

    media_info = (
        (tweet_info.get("extended_entities") or {}).get("media")
        or (tweet_info.get("entities") or {}).get("media")
        or []
    )
    if not media_info:
        log.warning("No media.", tweet_id=tweet_id)
        return None

    user_result = ((data.get("core") or {}).get("user_results") or {}).get("result")
    user = _extract_graphql_user(
        user_result,
        fallback_id=tweet_info.get("user_id_str") or 0,
    )
    if not user:
        log.warning("Scraping failed: missing user info.", tweet_id=tweet_id)
        return None

    quote_info: Optional[Tweet] = None
    quote_container = data.get("quoted_status_result")
    quote_result = (
        (quote_container or {}).get("result")
        if isinstance(quote_container, dict)
        else None
    )
    if isinstance(quote_result, dict) and "tombstone" not in quote_result:
        qinfo = quote_result.get("legacy") or {}
        if qinfo:
            q_user_result = (
                (quote_result.get("core") or {}).get("user_results") or {}
            ).get("result")
            q_user = _extract_graphql_user(
                q_user_result,
                fallback_id=qinfo.get("user_id_str") or 0,
            )
            # build the url from the api data: the permalink has the case of
            # the username as it was typed and a tracking query
            if q_user and qinfo.get("id_str"):
                quote_url = TWI["link"].format(id=qinfo["id_str"], author=q_user.username)
            else:
                quote_url = clean_url(
                    (tweet_info.get("quoted_status_permalink") or {}).get("expanded")
                    or ""
                )
            quote_info = Tweet(
                url=quote_url,
                date=_parse_timestamp(qinfo["created_at"]),
                rawContent=qinfo["full_text"],
                renderedContent=qinfo["full_text"],
                id=int(qinfo["id_str"]),
                user=q_user,
                replyCount=int(qinfo.get("reply_count", 0)),
                retweetCount=int(qinfo.get("retweet_count", 0)),
                likeCount=int(qinfo.get("favorite_count", 0)),
                quoteCount=int(qinfo.get("quote_count", 0)),
                conversationId=int(qinfo.get("conversation_id_str") or qinfo["id_str"]),
                lang=qinfo.get("lang", "und"),
            )

    parsed_id = int(tweet_info["id_str"])

    return Tweet(
        url=TWI["link"].format(
            id=parsed_id,
            author=user.username,
        ),
        date=_parse_timestamp(tweet_info["created_at"]),
        rawContent=tweet_info["full_text"],
        renderedContent=tweet_info["full_text"],
        id=parsed_id,
        user=user,
        replyCount=int(tweet_info.get("reply_count", 0)),
        retweetCount=int(tweet_info.get("retweet_count", 0)),
        likeCount=int(tweet_info.get("favorite_count", 0)),
        quoteCount=int(tweet_info.get("quote_count", 0)),
        conversationId=int(tweet_info.get("conversation_id_str") or parsed_id),
        lang=tweet_info.get("lang", "und"),
        links=_entity_links(tweet_info.get("entities") or {}) or None,
        quotedTweet=quote_info,
        media=_build_media_list(media_info),
    )


async def process_twitter_medium(medium: Medium) -> Optional[TweetContent]:
    """Processes a single Tweet medium item into a TweetContent entry."""
    if isinstance(medium, Photo):
        matched = re.search(TWI["file"], medium.fullUrl)
        if not matched:
            log.critical("Couldn't parse photo URL.", url=medium.fullUrl)
            return None
        link = next(
            TWI["image"].format(**matched.groupdict(), size=size) for size in QUALITY
        )
        return TweetContent(
            "photo",
            link,
            await get_file_size(link),
            medium.previewUrl,
        )

    if isinstance(medium, (Video, Gif)):
        # the best quality first
        mp4_variants = sorted(
            (v for v in medium.variants if v.contentType == "video/mp4"),
            key=lambda v: v.bitrate or 0,
            reverse=True,
        )
        if not mp4_variants:
            log.warning("No suitable MP4 variant found.", media_type=medium.kind)
            return None
        # the best variant that is not too big; an unknown size is accepted
        for best_variant in mp4_variants:
            size = await get_file_size(best_variant.url)
            if not size or size <= MAX_VIDEO_SIZE:
                break
        else:
            # best_variant is now the smallest one
            log.warning(
                "Every MP4 variant is over the size limit, using the smallest.",
                media_type=medium.kind,
                size=size,
            )
        return TweetContent(
            "video",
            best_variant.url,
            size,
            medium.thumbnailUrl,
        )

    log.critical("Unknown medium format.", medium_type=medium.__class__.__name__)
    return None


async def get_twitter_media(media: list[Medium]) -> Optional[list[TweetContent]]:
    """Collects processed media items from a tweet."""
    content: list[TweetContent] = []
    for medium in media:
        item = await process_twitter_medium(medium)
        if not item:
            return None
        content.append(item)
    return content


def normalize_twitter_links(text: str) -> str:
    """Replaces x.com links with twitter.com ones."""
    return XCOM_RE.sub(r"\g<scheme>twitter.com", text)


def _drop_query_keys(query: str, keys: frozenset[str]) -> str:
    """Removes given keys from a query, everything else is kept byte for byte."""
    return "&".join(
        part for part in query.split("&") if part.split("=", 1)[0] not in keys
    )


def clean_url(url: str, quote: Optional[Tweet] = None) -> str:
    """Removes tracking garbage from a url.

    * twitter tweet links lose the whole query ("?s=20", "?t=...&s=46", "?a=...");
      if such a link points to the quoted tweet it is replaced with the quote's
      own url, rebuilt from the api data (so the author has the proper case),
    * youtube links lose the "si" key, other keys (like "t=" timecode) stay,
    * everything else is returned as is.
    """
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if host in TWITTER_HOSTS and (matched := STATUS_PATH_RE.match(parts.path)):
        if (
            quote
            and quote.user
            and quote.url
            and not matched["rest"]
            and int(matched["id"]) == quote.id
        ):
            return quote.url
        return urlunsplit(parts._replace(query=""))
    if host in YOUTUBE_HOSTS and parts.query:
        query = _drop_query_keys(parts.query, YOUTUBE_TRACKING_KEYS)
        return urlunsplit(parts._replace(query=query))
    return url


def clean_text_urls(text: str, quote: Optional[Tweet] = None) -> str:
    """Applies `clean_url` to every url in the text."""

    def replace(matched: re.Match) -> str:
        url, tail = matched.group(0), ""
        while url and (
            url[-1] in URL_TRAILING_PUNCTUATION
            or (url[-1] == ")" and url.count(")") > url.count("("))
        ):
            url, tail = url[:-1], url[-1] + tail
        return clean_url(url, quote) + tail

    return URL_RE.sub(replace, text)


def _format_tweet_text(tweet: Tweet) -> str:
    """Returns tweet text with every t.co link replaced by the real one.

    * regular links are replaced with their expanded version,
    * links to the tweet's own media are removed,
    * x.com links are replaced with twitter.com ones,
    * tracking garbage is removed from links (see `clean_url`),
    * links to the quoted tweet are rebuilt from the api data,
    * the quoted tweet link is appended unless the text already has it.

    Must give the same text as `expand_text_links` of api.py.
    """
    text = tweet.rawContent or ""
    for link in tweet.links or []:
        if not link.tcourl:
            continue
        text = text.replace(link.tcourl, "" if link.media else link.url)
    # remove media links that the source didn't report as links
    text = re.sub(TWI["media"], "", text).strip()
    # some sources give the text with x.com links already
    text = normalize_twitter_links(text)
    quote = tweet.quotedTweet
    text = clean_text_urls(text, quote)
    # place quoted tweet link after 2 new lines, but don't duplicate it
    if quote and quote.url and str(quote.id) not in text:
        text = f"{text}\n\n{quote.url}"
    return text


async def process_tweet(tweet: Tweet) -> Optional[ArtWorkMedia]:
    """Processes a Tweet into an ArtWorkMedia tuple."""
    if not tweet.media or not tweet.user:
        log.warning("Tweet missing media or user.", tweet_id=tweet.id)
        return None

    content = await get_twitter_media(tweet.media)
    if not content:
        log.warning("Failed to resolve media links.", tweet_id=tweet.id)
        return None

    formatted_text = await unescape_html(_format_tweet_text(tweet))

    return ArtWorkMedia(
        TWI["link"].format(id=tweet.id, author=tweet.user.username),
        TWI["type"],
        int(tweet.id),
        tuple(item.type for item in content),
        int(tweet.user.id),
        tweet.user.displayname,
        tweet.user.username,
        tweet.date,
        "",
        formatted_text,
        tuple(item.link for item in content),
        tuple(item.size for item in content),
        tuple(item.thumb for item in content),
    )


async def get_twitter_links(tweet_id: int | str) -> Optional[ArtWorkMedia]:
    """Fetches a tweet across fallback sources and returns processed media."""
    try:
        parsed_id = int(tweet_id)
    except (ValueError, TypeError):
        log.error("Invalid tweet id.", tweet_id=tweet_id)
        return None

    tweet: Optional[Tweet] = None
    for fetcher in (
        get_from_secret_api,
        get_from_twimg_api,
        get_from_twitter_api,
    ):
        try:
            tweet = await fetcher(parsed_id)
        except Exception as ex:
            log.warning(
                "Fetcher failed, trying next source.",
                fetcher=fetcher.__name__,
                tweet_id=parsed_id,
                error=str(ex),
                exc_info=True,
            )
            tweet = None

        if tweet:
            break

    if not tweet:
        log.error("No tweet found across all sources.", tweet_id=parsed_id)
        return None

    if not tweet.media:
        log.error("Tweet contains no media.", tweet_id=parsed_id)
        return None

    return await process_tweet(tweet)
