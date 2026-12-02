"""Minimal, cache-friendly TMDB v3 client."""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
import time
from typing import Any

import httpx

from .models import ParsedRelease, TMDBMatch

log = logging.getLogger(__name__)

API = "https://api.themoviedb.org/3"
IMAGE = "https://image.tmdb.org/t/p/w200"


class TMDBError(RuntimeError):
    pass


def _normalize_title(value: str) -> str:
    value = (value or "").casefold()
    value = re.sub(r"[\s\-–—:：,，.。'’\"!！?？()（）\[\]【】·・&+]", "", value)
    return value.strip()


def _keywords(data: dict) -> list[str]:
    block = data.get("keywords") or {}
    items = block.get("keywords") or block.get("results") or []
    result: list[str] = []
    for item in items:
        name = str(item.get("name") or "").strip()
        if name and name not in result:
            result.append(name)
    return result


def _genre_ids(values) -> list[int]:
    result: list[int] = []
    for value in values or []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number not in result:
            result.append(number)
    return result


def title_similarity(a: str, b: str) -> float:
    a_norm = _normalize_title(a)
    b_norm = _normalize_title(b)
    if not a_norm or not b_norm:
        return 0.0
    if a_norm == b_norm:
        return 1.0
    if a_norm in b_norm or b_norm in a_norm:
        return 0.82
    return difflib.SequenceMatcher(None, a_norm, b_norm).ratio()


def is_chinese_title(value: str) -> bool:
    """True for a Chinese-language title.

    Japanese titles often contain kanji (e.g. ドクターX ～外科医・大門未知子～),
    so presence of Han characters alone is not enough: any kana means the
    title is Japanese and must not be treated as the localized Chinese title.
    """
    text = str(value or "")
    if any("\u3040" <= char <= "\u30ff" for char in text):
        return False
    return any("\u3400" <= char <= "\u4dbf" or "\u4e00" <= char <= "\u9fff" for char in text)


class TMDBClient:
    def __init__(
        self,
        token: str,
        *,
        language: str = "zh-CN",
        fallback_language: str = "en-US",
        db: Any = None,
        timeout: float = 15.0,
        proxy: str = "",
    ) -> None:
        self.token = (token or "").strip()
        self.language = language or "zh-CN"
        self.fallback_language = fallback_language or "en-US"
        self.db = db
        self.timeout = timeout
        self.proxy = (proxy or "").strip()
        self._client: httpx.Client | None = None

    # ------------------------------------------------------------------
    @property
    def enabled(self) -> bool:
        return bool(self.token)

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                base_url=API,
                timeout=self.timeout,
                follow_redirects=True,
                proxy=self.proxy or None,
                trust_env=not bool(self.proxy),
                headers={"User-Agent": "my-rename/0.2 (+https://github.com/)"},
            )
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def _auth(self) -> tuple[dict, dict]:
        if self.token.startswith("eyJ") or len(self.token) > 60:
            return {"Authorization": f"Bearer {self.token}"}, {}
        return {}, {"api_key": self.token}

    # ------------------------------------------------------------------
    def _request(self, path: str, params: dict | None = None, ttl: float = 3600) -> dict:
        if not self.enabled:
            raise TMDBError("未配置 TMDB Token")
        params = {k: v for k, v in (params or {}).items() if v not in (None, "")}
        key_raw = path + "?" + json.dumps(params, sort_keys=True, ensure_ascii=False)
        key = hashlib.sha1(key_raw.encode("utf-8")).hexdigest()
        if self.db is not None:
            cached = self.db.cache_get("tmdb", key)
            if cached is not None:
                return cached

        headers, auth_params = self._auth()
        request_params = {**auth_params, **params}
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                response = self._http().get(path, params=request_params, headers=headers)
                if response.status_code == 401:
                    raise TMDBError("TMDB Token 无效或已过期（401）")
                if response.status_code == 404:
                    raise TMDBError("TMDB 资源不存在（404）")
                if response.status_code == 429:
                    wait = min(5.0, 1.0 * (attempt + 1))
                    log.warning("TMDB rate limited, retrying in %.1fs", wait)
                    time.sleep(wait)
                    continue
                if response.status_code >= 500:
                    last_error = TMDBError(f"TMDB 服务错误（{response.status_code}）")
                    time.sleep(0.8 * (attempt + 1))
                    continue
                response.raise_for_status()
                data = response.json()
                if self.db is not None:
                    self.db.cache_set("tmdb", key, data, ttl)
                return data
            except TMDBError:
                raise
            except (httpx.HTTPError, json.JSONDecodeError) as exc:
                last_error = exc
                time.sleep(0.4 * (attempt + 1))
        raise TMDBError(f"TMDB 请求失败：{last_error}")

    # ------------------------------------------------------------------
    def test(self) -> dict:
        """Check the TMDB API and image CDN, through the configured proxy."""
        headers, auth_params = self._auth()
        params = {"language": self.language, **auth_params}
        result = {
            "ok": False,
            "proxy": self.proxy,
            "api": {"ok": False, "status": 0, "ms": 0, "error": "", "url": API},
            "image": {"ok": False, "status": 0, "ms": 0, "error": "", "url": ""},
        }
        started = time.perf_counter()
        poster_path = ""
        try:
            response = self._http().get(
                "/movie/550", params=params, headers=headers
            )
            result["api"].update({
                "status": response.status_code,
                "ms": round((time.perf_counter() - started) * 1000),
                "ok": response.is_success,
            })
            if response.is_success:
                payload = response.json()
                poster_path = str(payload.get("poster_path") or "")
            else:
                result["api"]["error"] = f"HTTP {response.status_code}"
        except Exception as exc:
            result["api"]["error"] = str(exc)
            result["api"]["ms"] = round((time.perf_counter() - started) * 1000)

        if poster_path:
            image_url = f"https://image.tmdb.org/t/p/w200{poster_path}"
            result["image"]["url"] = image_url
            started = time.perf_counter()
            try:
                response = self._http().get(image_url, headers=headers)
                result["image"].update({
                    "status": response.status_code,
                    "ms": round((time.perf_counter() - started) * 1000),
                    "ok": response.is_success,
                })
                if not response.is_success:
                    result["image"]["error"] = f"HTTP {response.status_code}"
            except Exception as exc:
                result["image"]["error"] = str(exc)
                result["image"]["ms"] = round((time.perf_counter() - started) * 1000)
        else:
            if not result["api"]["error"]:
                result["image"]["error"] = "API 未返回海报路径"

        result["ok"] = bool(result["api"]["ok"] and result["image"]["ok"])
        return result

    def languages(self) -> list[dict]:
        """Return TMDB's officially supported language tags."""
        data = self._request("/configuration/languages", {}, ttl=7 * 86400)
        result = []
        for item in data if isinstance(data, list) else []:
            code = str(item.get("iso_639_1") or "").strip()
            if not code:
                continue
            result.append({
                "code": code,
                "name": str(item.get("name") or item.get("english_name") or code),
                "english_name": str(item.get("english_name") or item.get("name") or code),
            })
        # TMDB accepts region variants even when the configuration endpoint
        # only returns the base language.  Keep both default Chinese variants.
        known = {item["code"] for item in result}
        for code, name in (("zh-CN", "简体中文"), ("zh-SG", "新加坡中文"), ("zh-TW", "繁体中文")):
            if code not in known:
                result.append({"code": code, "name": name, "english_name": name})
        result.sort(key=lambda item: (item["code"] != "zh-CN", item["name"].casefold()))
        return result

    def search(self, query: str, media_type: str, year: int | None = None, *, language: str | None = None) -> list[dict]:
        if not query.strip():
            return []
        if media_type == "tv":
            params = {
                "query": query,
                "language": language or self.language,
                "include_adult": "false",
            }
            if year:
                params["first_air_date_year"] = year
            data = self._request("/search/tv", params, ttl=6 * 3600)
            return data.get("results", []) or []
        params = {
            "query": query,
            "language": language or self.language,
            "include_adult": "false",
        }
        if year:
            params["year"] = year
        data = self._request("/search/movie", params, ttl=6 * 3600)
        return data.get("results", []) or []

    def _to_match(self, item: dict, media_type: str) -> TMDBMatch:
        if media_type == "tv":
            title = item.get("name") or item.get("original_name") or ""
            original = item.get("original_name") or ""
            date = item.get("first_air_date") or ""
        else:
            title = item.get("title") or item.get("original_title") or ""
            original = item.get("original_title") or ""
            date = item.get("release_date") or ""
        year = None
        match = re.match(r"(\d{4})", str(date))
        if match:
            year = int(match.group(1))
        return TMDBMatch(
            tmdb_id=int(item.get("id")) if item.get("id") else None,
            media_type=media_type,
            title=title,
            original_title=original,
            year=year,
            poster_path=item.get("poster_path") or "",
            overview=(item.get("overview") or "")[:1200],
            popularity=float(item.get("popularity") or 0),
            vote_average=float(item.get("vote_average") or 0),
            genres=[str(name) for name in (item.get("genres") or []) if str(name)],
            genre_ids=_genre_ids(item.get("genre_ids")),
            origin_country=[str(code) for code in (item.get("origin_country") or [])],
            original_language=str(item.get("original_language") or ""),
            show_type=str(item.get("type") or "") if media_type == "tv" else "",
        )

    def search_matches(
        self, query: str, media_type: str, year: int | None = None
    ) -> list[TMDBMatch]:
        results = self.search(query, media_type, year)
        return [self._to_match(item, media_type) for item in results]

    # ------------------------------------------------------------------
    def candidates(self, parsed: ParsedRelease, *, limit: int = 8) -> list[TMDBMatch]:
        if not self.enabled:
            return []
        types = ["tv"] if parsed.media_type == "tv" else ["movie", "tv"]
        queries = [parsed.title, *parsed.title_variants]
        # de-duplicate and keep the two most useful variants
        seen: set[str] = set()
        clean_queries: list[str] = []
        for query in queries:
            key = query.casefold().strip()
            if query and key not in seen:
                seen.add(key)
                clean_queries.append(query)
        clean_queries = clean_queries[:3]

        by_id: dict[tuple[str, int], TMDBMatch] = {}
        for media_type in types:
            for query in clean_queries:
                try:
                    results = self.search(query, media_type, parsed.year)
                    if not results and parsed.year:
                        results = self.search(query, media_type, None)
                    # English fallback improves Chinese releases that only
                    # carry an English scene title.
                except TMDBError as exc:
                    log.warning("TMDB search failed (%s/%s): %s", media_type, query, exc)
                    continue
                for item in results[:20]:
                    match = self._to_match(item, media_type)
                    if not match.tmdb_id:
                        continue
                    key = (media_type, match.tmdb_id)
                    if key not in by_id:
                        by_id[key] = match

        ranked = sorted(
            by_id.values(),
            key=lambda m: self._raw_score(parsed, m),
            reverse=True,
        )
        for match in ranked:
            raw = self._raw_score(parsed, match)
            match.raw_score = round(raw, 4)
            match.score = round(min(1.0, raw), 4)
        return ranked[:limit]

    def score(self, parsed: ParsedRelease, match: TMDBMatch) -> float:
        return min(1.0, self._raw_score(parsed, match))

    def _raw_score(self, parsed: ParsedRelease, match: TMDBMatch, extra_titles: list[str] | None = None) -> float:
        titles = [parsed.title, *parsed.title_variants]
        compared = [match.title, match.original_title]
        if extra_titles:
            compared += [t for t in extra_titles if t]
        best = 0.0
        for title in titles:
            for candidate in compared:
                best = max(best, title_similarity(title, candidate))
        score = best
        if parsed.year and match.year:
            delta = abs(parsed.year - match.year)
            if delta == 0:
                score += 0.16
            elif delta == 1:
                score += 0.05
            else:
                score -= 0.12
        if parsed.media_type == match.media_type:
            score += 0.08
        else:
            score -= 0.10
        score += min(match.popularity / 4000.0, 0.03)
        if match.vote_average >= 7:
            score += 0.01
        return max(0.0, score)

    # ------------------------------------------------------------------
    def _is_exact_title_year(self, parsed: ParsedRelease, match: TMDBMatch, extra_titles: list[str] | None = None) -> bool:
        if parsed.year and match.year != parsed.year:
            return False
        titles = [parsed.title, *parsed.title_variants]
        candidates = [match.title, match.original_title]
        if extra_titles:
            candidates += [t for t in extra_titles if t]
        for title in titles:
            normalized = _normalize_title(title)
            if not normalized:
                continue
            for candidate in candidates:
                if normalized == _normalize_title(candidate):
                    return True
        return False

    def match(
        self, parsed: ParsedRelease, *, threshold: float = 0.55
    ) -> tuple[TMDBMatch | None, list[TMDBMatch]]:
        if self.enabled and self.db is not None and hasattr(self.db, "match_alias"):
            types = ["tv"] if parsed.media_type == "tv" else ["movie", "tv"]
            for title in [parsed.title, *parsed.title_variants]:
                for media_type in types:
                    tmdb_id = self.db.match_alias(title, parsed.year, media_type)
                    if not tmdb_id:
                        continue
                    try:
                        remembered = self.lookup(tmdb_id, media_type)
                    except TMDBError:
                        continue
                    if remembered is not None:
                        remembered.auto = True
                        remembered.score = 1.0
                        remembered.raw_score = 1.0
                        return remembered, [remembered]
        candidates = self.candidates(parsed)
        if not candidates:
            return None, []
        exact = [item for item in candidates if self._is_exact_title_year(parsed, item)]
        alias_map: dict[int, list[str]] = {}
        if not exact and candidates[0].raw_score < threshold:
            # 别名重打分：文件名中文、TMDB 原题韩文/日文/英文的剧
            # （如 暴风圈 vs 북극성）标题相似度过不了阈值——查一次地区
            # 别名（按 id 缓存 7 天）后重算，别名精确命中含年份时直接
            # 按 exact 自动匹配。
            for match in candidates[:3]:
                if match.raw_score >= threshold:
                    continue
                aliases = self._alias_titles(match)
                if aliases:
                    alias_map[int(match.tmdb_id)] = aliases
                    raw = self._raw_score(parsed, match, extra_titles=aliases)
                    if raw > match.raw_score:
                        match.raw_score = round(raw, 4)
                        match.score = round(min(1.0, raw), 4)
            if alias_map:
                candidates = sorted(candidates, key=lambda m: m.raw_score, reverse=True)
                exact = [
                    item for item in candidates
                    if self._is_exact_title_year(parsed, item, alias_map.get(int(item.tmdb_id)))
                ]
        if exact:
            best = exact[0]
            best.auto = True
            return best, candidates
        best = candidates[0]
        auto = best.raw_score >= threshold
        if auto and len(candidates) > 1 and candidates[1].raw_score >= best.raw_score - 0.02:
            # Too close to call automatically; let the user decide.
            auto = False
        best.auto = auto
        return (best if auto else None), candidates

    # ------------------------------------------------------------------
    def details(self, tmdb_id: int, media_type: str, *, language: str | None = None) -> dict:
        path = f"/{'tv' if media_type == 'tv' else 'movie'}/{int(tmdb_id)}"
        return self._request(
            path,
            {"language": language or self.language, "append_to_response": "external_ids,keywords"},
            ttl=7 * 86400,
        )

    def season(self, tv_id: int, season: int, *, language: str | None = None) -> dict:
        """Fetch a whole season at once (episode titles for the batch)."""
        path = f"/tv/{int(tv_id)}/season/{int(season)}"
        return self._request(path, {"language": language or self.language}, ttl=7 * 86400)

    def episode(self, tv_id: int, season: int, episode: int, *, language: str | None = None) -> dict:
        # One season request (cached for 7 days) replaces one RPC per episode:
        # a 30-episode season used to cost 30 sequential TMDB calls.
        data = self.season(tv_id, season, language=language)
        try:
            wanted = int(episode)
        except (TypeError, ValueError):
            wanted = -1
        for item in data.get("episodes") or []:
            try:
                if int(item.get("episode_number") or -1) == wanted:
                    return item
            except (TypeError, ValueError):
                continue
        raise TMDBError("TMDB 集数不存在")

    @staticmethod
    def _platforms(data: dict) -> list[str]:
        result = []
        for item in (data.get("networks") or []):
            name = str(item.get("name") or "").strip()
            if name and name not in result:
                result.append(name)
        return result

    def lookup(self, tmdb_id: int, media_type: str) -> TMDBMatch | None:
        """Resolve an exact TMDB id to a match object."""
        data = self.details(int(tmdb_id), media_type)
        if media_type == "tv":
            title = data.get("name") or data.get("original_name") or ""
            original = data.get("original_name") or ""
            date = data.get("first_air_date") or ""
        else:
            title = data.get("title") or data.get("original_title") or ""
            original = data.get("original_title") or ""
            date = data.get("release_date") or ""
        if not title:
            return None
        year = int(date[:4]) if date[:4].isdigit() else None
        fallback_title = self._fallback_title(int(tmdb_id), media_type, title)
        if fallback_title:
            title = fallback_title
            try:
                fallback_data = self.details(int(tmdb_id), media_type, language=self.fallback_language)
                data = {**data, **fallback_data}
            except TMDBError:
                pass
        return TMDBMatch(
            tmdb_id=int(tmdb_id), media_type=media_type,
            title=title, original_title=original, year=year,
            poster_path=data.get("poster_path") or "",
            overview=(data.get("overview") or "")[:1200],
            popularity=float(data.get("popularity") or 0),
            vote_average=float(data.get("vote_average") or 0),
            imdb_id=(data.get("external_ids") or {}).get("imdb_id") or "",
            genres=[str(g.get("name") or "") for g in (data.get("genres") or []) if g.get("name")],
            genre_ids=_genre_ids([g.get("id") for g in (data.get("genres") or [])]),
            keywords=_keywords(data),
            origin_country=[str(c) for c in (data.get("origin_country") or [])],
            production_countries=[
                str(c.get("iso_3166_1") or "")
                for c in (data.get("production_countries") or [])
                if c.get("iso_3166_1")
            ],
            original_language=str(data.get("original_language") or ""),
            platforms=self._platforms(data),
            show_type=str(data.get("type") or "") if media_type == "tv" else "",
        )

    def alternative_titles(self, tmdb_id: int, media_type: str) -> dict:
        """Country aliases (not translations) — the only source for Chinese
        titles on shows that never got an official zh-CN translation."""
        if media_type == "tv":
            path = f"/tv/{int(tmdb_id)}/alternative_titles"
        else:
            path = f"/movie/{int(tmdb_id)}/alternative_titles"
        return self._request(path, None, ttl=7 * 86400)

    def _alias_titles(self, match: TMDBMatch) -> list[str]:
        """All alias titles for one candidate (empty on TMDBError)."""
        try:
            data = self.alternative_titles(match.tmdb_id, match.media_type)
        except TMDBError:
            return []
        entries = data.get("results") or data.get("titles") or []
        return [str(item.get("title") or "").strip() for item in entries if item.get("title")]

    def _chinese_alias(self, tmdb_id: int, media_type: str) -> str:
        """First Chinese alias from CN/SG/HK/TW/MO regions, or ""."""
        try:
            data = self.alternative_titles(tmdb_id, media_type)
        except TMDBError:
            return ""
        entries = data.get("results") or data.get("titles") or []
        for region in ("CN", "SG", "HK", "TW", "MO"):
            for item in entries:
                if (item.get("iso_3166_1") or item.get("country")) != region:
                    continue
                title = str(item.get("title") or "").strip()
                if title and is_chinese_title(title):
                    return title
        return ""

    def _fallback_title(self, tmdb_id: int, media_type: str, primary_title: str) -> str:
        if is_chinese_title(primary_title):
            return ""
        secondary = (self.fallback_language or "").strip()
        if not secondary or secondary == self.language:
            return self._chinese_alias(tmdb_id, media_type)
        try:
            data = self.details(tmdb_id, media_type, language=secondary)
        except TMDBError:
            return self._chinese_alias(tmdb_id, media_type)
        if media_type == "tv":
            title = data.get("name") or data.get("original_name") or ""
        else:
            title = data.get("title") or data.get("original_title") or ""
        if is_chinese_title(title):
            return title
        # Secondary language had no translation either: fall back to the
        # country aliases (many JP/KR shows only have a CN/HK alias).
        return self._chinese_alias(tmdb_id, media_type)

    def enrich(self, match: TMDBMatch, *, season: int | None = None, episode: int | None = None) -> TMDBMatch:
        try:
            data = self.details(match.tmdb_id, match.media_type)
        except TMDBError:
            return match
        if match.media_type == "tv":
            match.title = data.get("name") or match.title
            match.original_title = data.get("original_name") or match.original_title
            date = data.get("first_air_date") or ""
        else:
            match.title = data.get("title") or match.title
            match.original_title = data.get("original_title") or match.original_title
            date = data.get("release_date") or ""
        if date[:4].isdigit():
            match.year = int(date[:4])
        fallback_title = self._fallback_title(match.tmdb_id, match.media_type, match.title)
        if fallback_title:
            match.title = fallback_title
            fallback_data = self.details(match.tmdb_id, match.media_type, language=self.fallback_language)
            match.overview = (fallback_data.get("overview") or match.overview)[:1200]
            match.poster_path = fallback_data.get("poster_path") or match.poster_path
        else:
            match.overview = (data.get("overview") or match.overview)[:1200]
        match.poster_path = data.get("poster_path") or match.poster_path
        match.popularity = float(data.get("popularity") or match.popularity)
        match.vote_average = float(data.get("vote_average") or match.vote_average)
        external = data.get("external_ids") or {}
        match.imdb_id = external.get("imdb_id") or match.imdb_id
        match.genres = [
            str(genre.get("name") or "")
            for genre in (data.get("genres") or [])
            if genre.get("name")
        ]
        match.genre_ids = _genre_ids(
            [genre.get("id") for genre in (data.get("genres") or [])]
        ) or match.genre_ids
        match.keywords = _keywords(data) or match.keywords
        match.origin_country = [str(code) for code in (data.get("origin_country") or [])]
        match.production_countries = [
            str(country.get("iso_3166_1") or "")
            for country in (data.get("production_countries") or [])
            if country.get("iso_3166_1")
        ]
        match.original_language = str(data.get("original_language") or match.original_language)
        match.show_type = str(data.get("type") or match.show_type) if match.media_type == "tv" else ""
        match.platforms = self._platforms(data)
        if match.media_type == "tv" and season and episode:
            try:
                ep = self.episode(match.tmdb_id, season, episode)
                match.episode_title = ep.get("name") or ""
            except TMDBError:
                pass
        return match
