"""SYNTHETIC YouTube Data API v3 payloads for tests only.

Shapes follow the official resource representations; all IDs and numbers are invented.
"""

from __future__ import annotations


def search_response(video_ids, next_page=None):
    body = {
        "kind": "youtube#searchListResponse",
        "regionCode": "TH",
        "pageInfo": {"totalResults": len(video_ids), "resultsPerPage": len(video_ids)},
        "items": [
            {
                "kind": "youtube#searchResult",
                "id": {"kind": "youtube#video", "videoId": vid},
                "snippet": {"channelId": "UCsynthetic1", "title": f"t {vid}"},
            }
            for vid in video_ids
        ],
    }
    if next_page:
        body["nextPageToken"] = next_page
    return body


def video_item(vid, views="1000", likes="50", comments="7", channel="UCsynthetic1", **over):
    stats = {"viewCount": views}
    if likes is not None:
        stats["likeCount"] = likes
    if comments is not None:
        stats["commentCount"] = comments
    item = {
        "kind": "youtube#video",
        "id": vid,
        "snippet": {
            "publishedAt": "2026-11-20T08:30:00Z",
            "channelId": channel,
            "title": f"รีวิว synthetic {vid}",
            "description": "synthetic",
            "categoryId": "26",
            "tags": ["รีวิว", "synthetic"],
            "defaultAudioLanguage": "th",
        },
        "contentDetails": {"duration": "PT8M12S"},
        "statistics": stats,
    }
    item.update(over)
    return item


def videos_response(items):
    return {"kind": "youtube#videoListResponse", "items": items}


def channels_response(channel_ids):
    return {
        "kind": "youtube#channelListResponse",
        "items": [
            {
                "id": cid,
                "snippet": {
                    "title": f"ch {cid}",
                    "country": "TH",
                    "publishedAt": "2019-01-01T00:00:00Z",
                },
                "statistics": {
                    "viewCount": "999999",
                    "subscriberCount": "12000",
                    "hiddenSubscriberCount": False,
                    "videoCount": "321",
                },
            }
            for cid in channel_ids
        ],
    }


def comment_threads_response(video_id, n=2, next_page=None, with_reply=True, prefix=""):
    items = []
    for i in range(n):
        thread = {
            "id": f"{prefix}thr{i}",
            "snippet": {
                "videoId": video_id,
                "topLevelComment": {
                    "id": f"{prefix}c{i}",
                    "snippet": {
                        "videoId": video_id,
                        "textOriginal": f"ความเห็นสังเคราะห์ {i}",
                        "textDisplay": f"ความเห็นสังเคราะห์ {i}",
                        "authorDisplayName": "SHOULD NOT BE STORED",
                        "authorChannelId": {"value": "UCprivate"},
                        "likeCount": i,
                        "publishedAt": "2026-11-21T10:00:00Z",
                        "updatedAt": "2026-11-21T10:00:00Z",
                    },
                },
                "totalReplyCount": 1 if with_reply else 0,
            },
        }
        if with_reply:
            thread["replies"] = {
                "comments": [
                    {
                        "id": f"{prefix}c{i}.r1",
                        "snippet": {
                            "videoId": video_id,
                            "parentId": f"{prefix}c{i}",
                            "textOriginal": "ตอบ",
                            "authorDisplayName": "SHOULD NOT BE STORED",
                            "likeCount": 0,
                            "publishedAt": "2026-11-22T10:00:00Z",
                        },
                    }
                ]
            }
        items.append(thread)
    body = {"kind": "youtube#commentThreadListResponse", "items": items}
    if next_page:
        body["nextPageToken"] = next_page
    return body


def error_response(code, reason, message="synthetic error"):
    return {
        "error": {
            "code": code,
            "message": message,
            "errors": [{"reason": reason, "domain": "youtube", "message": message}],
        }
    }
