import asyncio

from app.api import web_gateway


def test_multi_source_search_aggregates_all_three_providers(monkeypatch):
    async def no_rate_limit(_client_id):
        return None

    async def ddg(_query, _limit):
        return [{"title": "Official report", "url": "https://example.org/report", "provider": "DuckDuckGo"}]

    async def wiki(_query, _limit):
        return [{"provider": "Wikipedia", "title": "Example", "url": "https://ru.wikipedia.org/wiki/Example",
                 "text": "Encyclopedia summary", "trust": "secondary-encyclopedia"}]

    async def grok(_query, _limit):
        return [{"provider": "Grokipedia", "title": "Example entry", "url": "https://grokipedia.com/page/Example",
                 "text": "Grokipedia excerpt", "trust": "unverified-encyclopedia"}]

    monkeypatch.setattr(web_gateway, "_rate_limit", no_rate_limit)
    monkeypatch.setattr(web_gateway, "_ddg_search", ddg)
    monkeypatch.setattr(web_gateway, "_wikipedia_search", wiki)
    monkeypatch.setattr(web_gateway, "_grokipedia_search", grok)

    result = asyncio.run(web_gateway.multi_source_search(
        web_gateway.SourcesRequest(q="example topic", limit=3), None, None
    ))

    assert result["ok"] is True
    assert {source["provider"] for source in result["sources"]} == {
        "DuckDuckGo", "Wikipedia", "Grokipedia"
    }
    assert all(result["providers"][name]["ok"] for name in ("DuckDuckGo", "Wikipedia", "Grokipedia"))
    assert "primary sources" in result["claim_boundary"]


def test_multi_source_search_reports_partial_provider_failure(monkeypatch):
    async def no_rate_limit(_client_id):
        return None

    async def ddg(_query, _limit):
        return []

    async def wiki(_query, _limit):
        return [{"provider": "Wikipedia", "title": "Example", "url": "https://ru.wikipedia.org/wiki/Example",
                 "text": "Summary", "trust": "secondary-encyclopedia"}]

    async def grok(_query, _limit):
        raise RuntimeError("upstream unavailable")

    monkeypatch.setattr(web_gateway, "_rate_limit", no_rate_limit)
    monkeypatch.setattr(web_gateway, "_ddg_search", ddg)
    monkeypatch.setattr(web_gateway, "_wikipedia_search", wiki)
    monkeypatch.setattr(web_gateway, "_grokipedia_search", grok)

    result = asyncio.run(web_gateway.multi_source_search(
        web_gateway.SourcesRequest(q="example topic", limit=3), None, None
    ))

    assert result["ok"] is True
    assert result["providers"]["Grokipedia"]["ok"] is False
    assert result["providers"]["Wikipedia"]["ok"] is True
    assert len(result["sources"]) == 1
