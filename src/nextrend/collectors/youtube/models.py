"""Strict parsing of YouTube API resources into storage-ready records."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, field_validator


def _to_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("timestamp without timezone")
    return value.astimezone(UTC).replace(tzinfo=None)


class _Base(BaseModel):
    model_config = ConfigDict(frozen=True, str_strip_whitespace=True)


class VideoRecord(_Base):
    video_id: str = Field(min_length=1)
    channel_id: str = Field(min_length=1)
    title: str | None = None
    description: str | None = None
    published_at: datetime
    category_id: str | None = None
    default_language: str | None = None
    default_audio_language: str | None = None
    duration_iso8601: str | None = None
    tags_json: str | None = None
    view_count: NonNegativeInt | None = None
    like_count: NonNegativeInt | None = None
    comment_count: NonNegativeInt | None = None

    _utc = field_validator("published_at")(_to_naive_utc)

    @classmethod
    def from_api(cls, item: dict[str, Any]) -> VideoRecord:
        sn = item.get("snippet") or {}
        st = item.get("statistics") or {}
        tags = sn.get("tags")
        return cls(
            video_id=item.get("id") or "",
            channel_id=sn.get("channelId") or "",
            title=sn.get("title"),
            description=sn.get("description"),
            published_at=sn.get("publishedAt"),
            category_id=sn.get("categoryId"),
            default_language=sn.get("defaultLanguage"),
            default_audio_language=sn.get("defaultAudioLanguage"),
            duration_iso8601=(item.get("contentDetails") or {}).get("duration"),
            tags_json=json.dumps(tags, ensure_ascii=False) if tags else None,
            view_count=st.get("viewCount"),
            like_count=st.get("likeCount"),
            comment_count=st.get("commentCount"),
        )


class ChannelRecord(_Base):
    channel_id: str = Field(min_length=1)
    title: str | None = None
    country: str | None = None
    published_at: datetime | None = None
    subscriber_count: NonNegativeInt | None = None
    hidden_subscriber_count: bool | None = None
    video_count: NonNegativeInt | None = None
    view_count: NonNegativeInt | None = None

    @field_validator("published_at")
    @classmethod
    def _utc(cls, v: datetime | None) -> datetime | None:
        return None if v is None else _to_naive_utc(v)

    @classmethod
    def from_api(cls, item: dict[str, Any]) -> ChannelRecord:
        sn = item.get("snippet") or {}
        st = item.get("statistics") or {}
        return cls(
            channel_id=item.get("id") or "",
            title=sn.get("title"),
            country=sn.get("country"),
            published_at=sn.get("publishedAt"),
            subscriber_count=st.get("subscriberCount"),
            hidden_subscriber_count=st.get("hiddenSubscriberCount"),
            video_count=st.get("videoCount"),
            view_count=st.get("viewCount"),
        )


class CommentRecord(_Base):
    comment_id: str = Field(min_length=1)
    video_id: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    is_reply: bool
    text_original: str
    like_count: NonNegativeInt | None = None
    published_at: datetime
    updated_at: datetime | None = None

    _utc = field_validator("published_at")(_to_naive_utc)

    @field_validator("updated_at")
    @classmethod
    def _utc_opt(cls, v: datetime | None) -> datetime | None:
        return None if v is None else _to_naive_utc(v)

    @classmethod
    def from_api(cls, comment: dict[str, Any], *, thread_id: str, video_id: str, is_reply: bool):
        sn = comment.get("snippet") or {}
        return cls(
            comment_id=comment.get("id") or "",
            video_id=sn.get("videoId") or video_id,
            thread_id=thread_id,
            is_reply=is_reply,
            text_original=sn.get("textOriginal") or sn.get("textDisplay") or "",
            like_count=sn.get("likeCount"),
            published_at=sn.get("publishedAt"),
            updated_at=sn.get("updatedAt"),
        )


def scrub_personal_fields(obj: Any) -> Any:
    """Remove author identity fields from API payloads before they are stored."""
    if isinstance(obj, dict):
        return {k: scrub_personal_fields(v) for k, v in obj.items() if not k.startswith("author")}
    if isinstance(obj, list):
        return [scrub_personal_fields(v) for v in obj]
    return obj
