"""Live integration tests for Twitter backends, media resolution, and formatting.

These hit the real services, so they are for running from time to time:
    pytest yaminui/test/test_twitter_links.py -m live

Everything that doesn't need the network (parsing, text formatting, the video
size limit) is tested offline in test_twitter_sync.py.
"""

import os
import re

from typing import Optional

import pytest

from yaminui.api import twitter as tw
from yaminui.api.namedtuples import ArtWorkMedia, TweetContent
from yaminui.extra.settings import bot_settings

pytestmark = pytest.mark.live

# Known public tweet with media (update if a tweet is removed or changes)
LIVE_TWEET_ID = int(os.getenv("TEST_TWITTER_TWEET_ID", "2052384152918589462"))

# tracking garbage that must never reach the user
TWEET_LINK_WITH_QUERY_RE = re.compile(r"(?:twitter|x)\.com/\S+/status/\d+\?")
YOUTUBE_SI_RE = re.compile(r"(?:youtu\.be|youtube\.com)/\S*[?&]si=")


def _has_secret_api_config() -> bool:
    return bool(
        getattr(bot_settings, "secret_api_url", None)
        and getattr(bot_settings, "secret_api_key", None)
    )


def _has_graphql_cookies() -> bool:
    return bool(
        getattr(bot_settings, "tw_token", None)
        and getattr(bot_settings, "tw_cookie", None)
    )


def _assert_valid_tweet(tweet: Optional[tw.Tweet], *, source_name: str) -> tw.Tweet:
    assert tweet is not None, f"{source_name} returned None for tweet {LIVE_TWEET_ID}"
    assert int(tweet.id) == LIVE_TWEET_ID
    assert tweet.url.startswith("http")
    assert tweet.date is not None
    assert isinstance(tweet.rawContent, str) and len(tweet.rawContent.strip()) > 0
    assert tweet.user is not None
    assert tweet.user.username
    assert int(tweet.user.id) > 0
    assert tweet.media and len(tweet.media) > 0

    for medium in tweet.media:
        assert isinstance(medium, (tw.Photo, tw.Video, tw.Gif))
        if isinstance(medium, tw.Photo):
            assert medium.fullUrl.startswith("http")
            assert medium.previewUrl.startswith("http")
        else:
            assert medium.thumbnailUrl.startswith("http")
            assert len(medium.variants) > 0
            assert all(v.url.startswith("http") for v in medium.variants)

    if tweet.quotedTweet is not None:
        assert int(tweet.quotedTweet.id) > 0
        assert tweet.quotedTweet.url.startswith("http")
        assert isinstance(tweet.quotedTweet.rawContent, str)

    return tweet


async def _fetch_all_sources(tweet_id: int = LIVE_TWEET_ID) -> dict[str, tw.Tweet]:
    """Asks every source that is configured, returns the ones that answered."""
    sources = {"twimg": tw.get_from_twimg_api}
    if _has_secret_api_config():
        sources["secret_api"] = tw.get_from_secret_api
    if _has_graphql_cookies():
        sources["graphql"] = tw.get_from_twitter_api
    tweets = {}
    for name, fetch in sources.items():
        if tweet := await fetch(tweet_id):
            tweets[name] = tweet
    return tweets


def _assert_clean_text(text: str, *, where: str) -> None:
    assert "t.co/" not in text, f"{where}: unexpanded t.co link in {text!r}"
    assert (
        "pic.x.com" not in text and "pic.twitter.com" not in text
    ), f"{where}: media link left in {text!r}"
    assert not re.search(
        r"https?://(?:www\.|mobile\.)?x\.com", text
    ), f"{where}: x.com link left in {text!r}"
    assert not TWEET_LINK_WITH_QUERY_RE.search(
        text
    ), f"{where}: tracking query left in {text!r}"
    assert not YOUTUBE_SI_RE.search(text), f"{where}: youtube si= left in {text!r}"


# ---------------------------------------------------------------------------
# Live backend queries
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_live_secret_api():
    if not _has_secret_api_config():
        pytest.skip("secret_api_url or secret_api_key is not configured")

    tweet = await tw.get_from_secret_api(LIVE_TWEET_ID)
    _assert_valid_tweet(tweet, source_name="get_from_secret_api")


@pytest.mark.anyio
async def test_live_twimg_api():
    tweet = await tw.get_from_twimg_api(LIVE_TWEET_ID)
    _assert_valid_tweet(tweet, source_name="get_from_twimg_api")


@pytest.mark.anyio
async def test_live_twitter_graphql_api():
    if not _has_graphql_cookies():
        pytest.skip("tw_token or tw_cookie is not configured for gallery-dl GraphQL")

    tweet = await tw.get_from_twitter_api(LIVE_TWEET_ID)
    _assert_valid_tweet(tweet, source_name="get_from_twitter_api")


# ---------------------------------------------------------------------------
# Live media size lookup, text formatting & end-to-end pipeline
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_live_process_medium_and_file_size():
    tweet = await tw.get_from_twimg_api(LIVE_TWEET_ID)
    if tweet is None and _has_secret_api_config():
        tweet = await tw.get_from_secret_api(LIVE_TWEET_ID)
    if tweet is None and _has_graphql_cookies():
        tweet = await tw.get_from_twitter_api(LIVE_TWEET_ID)

    tweet = _assert_valid_tweet(tweet, source_name="live backend")

    item = await tw.process_twitter_medium(tweet.media[0])
    assert item is not None
    assert isinstance(item, TweetContent)
    assert item.type in ("photo", "video")
    assert item.link.startswith("http")
    assert item.thumb.startswith("http")
    assert item.size is not None and item.size > 0


@pytest.mark.anyio
async def test_live_get_twitter_links_end_to_end():
    result = await tw.get_twitter_links(LIVE_TWEET_ID)
    assert result is not None, f"get_twitter_links returned None for {LIVE_TWEET_ID}"
    assert isinstance(result, ArtWorkMedia)
    assert result.id == LIVE_TWEET_ID
    assert result.link.startswith("http")
    assert result.username
    assert result.user_id > 0
    assert len(result.media) > 0
    assert len(result.links) == len(result.media)
    assert len(result.sizes) == len(result.media)
    assert len(result.thumbs) == len(result.media)
    assert all(link.startswith("http") for link in result.links)
    assert all(size is not None and size > 0 for size in result.sizes)

    # Verify t.co links were expanded and media URLs stripped in the final text
    assert isinstance(result.desc, str) and len(result.desc) > 0
    assert "https://t.co/" not in result.desc
    # ... and no x.com links, no tracking garbage (see api.py clean_url)
    _assert_clean_text(result.desc, where="get_twitter_links")


@pytest.mark.anyio
async def test_live_every_source_gives_the_same_text():
    # whatever source answered, the user must see the same text
    tweets = await _fetch_all_sources()
    if len(tweets) < 2:
        pytest.skip("need at least two sources that answer")
    texts = {name: tw._format_tweet_text(t) for name, t in tweets.items()}
    assert len(set(texts.values())) == 1, texts
