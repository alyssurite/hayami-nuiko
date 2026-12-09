"""Offline tests for the twitter module (fast, no network).

The same tweet is given to every source in the format that source really
answers with, and the user must see the same text whatever source it was:

* PAYLOAD   - a real answer of api.py's /get_tweet (Tweet.to_json), so these
              tests break if either bot changes the contract,
* SYNDICATION - the format of cdn.syndication.twimg.com,
* GRAPHQL   - a raw tweet of gallery-dl's Twitter GraphQL extractor.

The tweet is the one of the "quote with tracking garbage" case: nonNo__12 quotes
Haku_8b, the link is typed as "haku_8b/status/...?s=46&t=...", and there is also
a youtube link with "si=" and a link to the tweet's own photo.
What the real services send is checked by the live tests (test_twitter_links.py).
"""

import json

from types import SimpleNamespace

import httpx
import pytest

from yaminui.api import twitter

TWEET_ID = 1739631430853083400
QUOTE_ID = 1736311046699413644

TEXT = "見て https://t.co/yt https://t.co/q https://t.co/pic"
EXPECTED_TEXT = (
    "見て https://youtu.be/rKQptWhAvO0?t=42 "
    "https://twitter.com/Haku_8b/status/1736311046699413644"
)
QUOTE_URL = "https://twitter.com/Haku_8b/status/1736311046699413644"

# links as the twitter api reports them
YOUTUBE = "https://youtu.be/rKQptWhAvO0?si=mO8AtdvbmK941IsI&t=42"
QUOTE_LINK = (
    "https://twitter.com/haku_8b/status/1736311046699413644?s=46&t=7i5bhWOZjW_c7kASbGVuxg"
)
PHOTO_LINK = "https://x.com/nonNo__12/status/1739631430853083400/photo/1"
PHOTO = "https://pbs.twimg.com/media/ABC.jpg"

# what /get_tweet of api.py answers
PAYLOAD = json.loads(r"""
{
 "url": "https://twitter.com/nonNo__12/status/1739631430853083400",
 "date": 1703319300.0,
 "rawContent": "見て https://t.co/yt https://t.co/q https://t.co/pic",
 "renderedContent": "見て https://t.co/yt https://t.co/q https://t.co/pic",
 "id": 1739631430853083400,
 "user": {
  "username": "nonNo__12",
  "id": 1111111,
  "displayname": "nonNo"
 },
 "replyCount": 1,
 "retweetCount": 20,
 "likeCount": 300,
 "quoteCount": 4,
 "conversationId": 1739631430853083400,
 "lang": "ja",
 "links": [
  {
   "text": null,
   "url": "https://youtu.be/rKQptWhAvO0?si=mO8AtdvbmK941IsI&t=42",
   "tcourl": "https://t.co/yt",
   "indices": [
    3,
    18
   ],
   "media": false
  },
  {
   "text": null,
   "url": "https://twitter.com/haku_8b/status/1736311046699413644?s=46&t=7i5bhWOZjW_c7kASbGVuxg",
   "tcourl": "https://t.co/q",
   "indices": [
    19,
    33
   ],
   "media": false
  },
  {
   "text": "pic.x.com/pic",
   "url": "https://x.com/nonNo__12/status/1739631430853083400/photo/1",
   "tcourl": "https://t.co/pic",
   "indices": [
    34,
    50
   ],
   "media": true
  }
 ],
 "media": [
  {
   "previewUrl": "https://pbs.twimg.com/media/ABC.jpg",
   "fullUrl": "https://pbs.twimg.com/media/ABC.jpg",
   "kind": "Photo",
   "altText": ""
  }
 ],
 "quotedTweet": {
  "url": "https://twitter.com/Haku_8b/status/1736311046699413644",
  "date": 1702546200.0,
  "rawContent": "新作です",
  "renderedContent": "新作です",
  "id": 1736311046699413644,
  "user": {
   "username": "Haku_8b",
   "id": 2222222,
   "displayname": "Haku"
  },
  "replyCount": 0,
  "retweetCount": 0,
  "likeCount": 0,
  "quoteCount": 0,
  "conversationId": 1736311046699413644,
  "lang": "ja",
  "links": null,
  "media": null,
  "quotedTweet": null
 }
}
""")

# what the syndication api answers
SYNDICATION = {
    "id_str": str(TWEET_ID),
    "created_at": "2023-12-23T08:15:00.000Z",
    "lang": "ja",
    "text": TEXT,
    "reply_count": 1,
    "favorite_count": 300,
    "user": {"id_str": "1111111", "screen_name": "nonNo__12", "name": "nonNo"},
    "entities": {
        "urls": [
            {
                "url": "https://t.co/yt",
                "expanded_url": YOUTUBE,
                "display_url": "youtu.be/rKQptWhAvO0",
                "indices": [3, 18],
            },
            {
                "url": "https://t.co/q",
                "expanded_url": QUOTE_LINK,
                "display_url": "twitter.com/haku_8b/status/\u2026",
                "indices": [19, 33],
            },
        ],
        "media": [
            {
                "url": "https://t.co/pic",
                "expanded_url": PHOTO_LINK,
                "display_url": "pic.x.com/pic",
                "indices": [34, 50],
            }
        ],
    },
    "mediaDetails": [{"type": "photo", "media_url_https": PHOTO}],
    "quoted_tweet": {
        "id_str": str(QUOTE_ID),
        "created_at": "2023-12-14T09:30:00.000Z",
        "text": "新作です",
        "lang": "ja",
        "user": {"id_str": "2222222", "screen_name": "Haku_8b", "name": "Haku"},
    },
}

# what gallery-dl's graphql extractor yields (it has no t.co links expanded)
GRAPHQL = {
    "rest_id": str(TWEET_ID),
    "core": {
        "user_results": {
            "result": {
                "rest_id": "1111111",
                "core": {"screen_name": "nonNo__12", "name": "nonNo"},
            }
        }
    },
    "legacy": {
        "id_str": str(TWEET_ID),
        "created_at": "Sat Dec 23 08:15:00 +0000 2023",
        "full_text": TEXT,
        "lang": "ja",
        "favorite_count": 300,
        "entities": {
            "urls": [
                {
                    "url": "https://t.co/yt",
                    "expanded_url": YOUTUBE,
                    "display_url": "youtu.be/rKQptWhAvO0",
                    "indices": [3, 18],
                },
                {
                    "url": "https://t.co/q",
                    "expanded_url": QUOTE_LINK,
                    "display_url": "twitter.com/haku_8b/status/\u2026",
                    "indices": [19, 33],
                },
            ],
            "media": [
                {
                    "url": "https://t.co/pic",
                    "expanded_url": PHOTO_LINK,
                    "display_url": "pic.x.com/pic",
                    "indices": [34, 50],
                }
            ],
        },
        "extended_entities": {"media": [{"type": "photo", "media_url_https": PHOTO}]},
        # it has the case as typed and a tracking query
        "quoted_status_permalink": {"expanded": QUOTE_LINK},
    },
    "quoted_status_result": {
        "result": {
            "rest_id": str(QUOTE_ID),
            "core": {
                "user_results": {
                    "result": {
                        "rest_id": "2222222",
                        "core": {"screen_name": "Haku_8b", "name": "Haku"},
                    }
                }
            },
            "legacy": {
                "id_str": str(QUOTE_ID),
                "created_at": "Thu Dec 14 09:30:00 +0000 2023",
                "full_text": "新作です",
            },
        }
    },
}


def fake_request(body):
    async def make_request(*args, **kwargs):
        return httpx.Response(200, content=json.dumps(body).encode())

    return make_request


@pytest.fixture(params=["secret_api", "twimg", "graphql"])
def fetch(request, monkeypatch):
    """Every source, answering with the same tweet in its own format."""
    if request.param == "secret_api":
        monkeypatch.setattr(
            twitter,
            "bot_settings",
            SimpleNamespace(secret_api_url="http://bot.test", secret_api_key="key"),
        )
        monkeypatch.setattr(twitter, "make_request", fake_request(PAYLOAD))
        return twitter.get_from_secret_api
    if request.param == "twimg":
        monkeypatch.setattr(twitter, "make_request", fake_request(SYNDICATION))
        return twitter.get_from_twimg_api

    async def graphql(tweet_id):
        return [GRAPHQL]

    monkeypatch.setattr(twitter, "get_info_from_twitter_graphql", graphql)
    return twitter.get_from_twitter_api


# ---------------------------------------------------------------------------
# every source gives the same tweet
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_every_source_gives_the_same_clean_text(fetch):
    tweet = await fetch(TWEET_ID)
    assert tweet.id == TWEET_ID
    assert twitter._format_tweet_text(tweet) == EXPECTED_TEXT


@pytest.mark.anyio
async def test_quote_link_is_built_from_api_data(fetch):
    # the link in the text is what the author typed (haku_8b, with a tracking
    # query), the quote must be named the way the api names it (Haku_8b)
    quote = (await fetch(TWEET_ID)).quotedTweet
    assert quote.id == QUOTE_ID
    assert quote.user.username == "Haku_8b"
    assert quote.url == QUOTE_URL


@pytest.mark.anyio
async def test_every_source_gives_aware_dates(fetch):
    tweet = await fetch(TWEET_ID)
    assert tweet.date.tzinfo is not None
    assert tweet.quotedTweet.date.tzinfo is not None


@pytest.mark.anyio
async def test_every_source_marks_the_media_link(fetch):
    tweet = await fetch(TWEET_ID)
    media_links = [link.tcourl for link in tweet.links or [] if link.media]
    # graphql has them in entities too, so no source leaves a media t.co behind
    assert media_links == ["https://t.co/pic"]


# ---------------------------------------------------------------------------
# api.py contract
# ---------------------------------------------------------------------------


def test_api_payload_links_keep_what_api_reported():
    tweet = twitter._build_tweet_from_bot_payload(PAYLOAD)
    assert [(link.tcourl, link.url, link.media) for link in tweet.links] == [
        ("https://t.co/yt", YOUTUBE, False),
        ("https://t.co/q", QUOTE_LINK, False),
        ("https://t.co/pic", PHOTO_LINK, True),
    ]


# ---------------------------------------------------------------------------
# twimg specifics
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_twimg_links_are_expanded_not_t_co_to_t_co(monkeypatch):
    # "url" of a raw entity is the t.co link, the real one is "expanded_url"
    monkeypatch.setattr(twitter, "make_request", fake_request(SYNDICATION))
    tweet = await twitter.get_from_twimg_api(TWEET_ID)
    assert [(link.tcourl, link.url, link.media) for link in tweet.links] == [
        ("https://t.co/yt", YOUTUBE, False),
        ("https://t.co/q", QUOTE_LINK, False),
        ("https://t.co/pic", PHOTO_LINK, True),
    ]


@pytest.mark.anyio
async def test_twimg_note_tweet_is_left_to_other_sources(monkeypatch):
    body = {**SYNDICATION, "note_tweet": {"id": "1"}}
    monkeypatch.setattr(twitter, "make_request", fake_request(body))
    assert await twitter.get_from_twimg_api(TWEET_ID) is None


# ---------------------------------------------------------------------------
# text
# ---------------------------------------------------------------------------


def make_tweet(text, *, quote=None, links=None):
    return twitter.Tweet(
        url="https://twitter.com/u/status/1",
        date=twitter._parse_timestamp(0),
        rawContent=text,
        renderedContent=text,
        id=1,
        user=twitter.User("u", 1),
        replyCount=0,
        retweetCount=0,
        likeCount=0,
        quoteCount=0,
        conversationId=1,
        lang="en",
        links=links,
        quotedTweet=quote,
    )


def test_quote_link_is_appended_when_the_text_has_none():
    quote = make_tweet("q")
    quote.id, quote.url = QUOTE_ID, QUOTE_URL
    assert twitter._format_tweet_text(make_tweet("comment", quote=quote)) == (
        f"comment\n\n{QUOTE_URL}"
    )


def test_quote_link_is_not_duplicated():
    quote = make_tweet("q")
    quote.id, quote.url = QUOTE_ID, QUOTE_URL
    tweet = make_tweet(f"see {QUOTE_LINK}", quote=quote)
    assert twitter._format_tweet_text(tweet) == f"see {QUOTE_URL}"


# ---------------------------------------------------------------------------
# end to end
# ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_get_twitter_links_falls_back_and_formats(monkeypatch):
    async def get_file_size(url):
        return 1234

    # no secret api configured: it answers nothing and twimg takes over
    monkeypatch.setattr(
        twitter,
        "bot_settings",
        SimpleNamespace(secret_api_url="", secret_api_key=""),
    )
    monkeypatch.setattr(twitter, "make_request", fake_request(SYNDICATION))
    monkeypatch.setattr(twitter, "get_file_size", get_file_size)

    result = await twitter.get_twitter_links(TWEET_ID)
    assert result.id == TWEET_ID
    assert result.username == "nonNo__12"
    assert result.desc == EXPECTED_TEXT
    assert result.sizes == (1234,)


# ---------------------------------------------------------------------------
# video size limit
# ---------------------------------------------------------------------------

MiB = 1 << 20
BIG, MID, SMALL = "https://v/big.mp4", "https://v/mid.mp4", "https://v/small.mp4"


def make_video(*, with_playlist=True):
    variants = [
        twitter.VideoVariant(SMALL, "video/mp4", 256000),
        twitter.VideoVariant(BIG, "video/mp4", 2176000),
        twitter.VideoVariant(MID, "video/mp4", 832000),
    ]
    if with_playlist:
        variants.append(
            twitter.VideoVariant("https://v/a.m3u8", "application/x-mpegURL", 0)
        )
    return twitter.Video(thumbnailUrl="https://v/thumb.jpg", variants=variants)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "sizes, expected",
    [
        # the best one fits
        ({BIG: 10 * MiB, MID: 5 * MiB, SMALL: 2 * MiB}, (BIG, 10 * MiB)),
        # exactly the limit still fits
        ({BIG: 50 * MiB, MID: 5 * MiB, SMALL: 2 * MiB}, (BIG, 50 * MiB)),
        # the best is too big, the next one is the best that fits
        ({BIG: 80 * MiB, MID: 30 * MiB, SMALL: 9 * MiB}, (MID, 30 * MiB)),
        ({BIG: 80 * MiB, MID: 60 * MiB, SMALL: 9 * MiB}, (SMALL, 9 * MiB)),
        # nothing fits: the smallest one is sent, the caller decides
        ({BIG: 90 * MiB, MID: 70 * MiB, SMALL: 60 * MiB}, (SMALL, 60 * MiB)),
        # an unknown size (the lookup failed) is not a reason to skip a variant
        ({BIG: 0, MID: 30 * MiB, SMALL: 9 * MiB}, (BIG, 0)),
        ({BIG: None, MID: 30 * MiB, SMALL: 9 * MiB}, (BIG, None)),
    ],
)
async def test_video_variant_must_fit_the_size_limit(monkeypatch, sizes, expected):
    async def get_file_size(url):
        return sizes[url]

    monkeypatch.setattr(twitter, "get_file_size", get_file_size)
    content = await twitter.process_twitter_medium(make_video())
    assert (content.link, content.size) == expected
    assert content.type == "video"
    assert content.thumb == "https://v/thumb.jpg"


@pytest.mark.anyio
async def test_video_without_mp4_is_rejected(monkeypatch):
    video = twitter.Video(
        thumbnailUrl="t",
        variants=[twitter.VideoVariant("https://v/a.m3u8", "application/x-mpegURL", 0)],
    )
    assert await twitter.process_twitter_medium(video) is None
