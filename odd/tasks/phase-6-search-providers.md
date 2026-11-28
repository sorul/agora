# Phase 6 T11 — Web search provider evaluation (2026-11-25)

Read-only desk research from the providers' official pricing and API
pages. No account was created and no real search was run.

## Unavailable

- Google Custom Search JSON API: closed to new customers; existing ones
  must migrate before 2027-01-01
  (https://developers.google.com/custom-search/v1/overview).
- Bing Web Search API: retired 2025-08-11
  (https://learn.microsoft.com/en-us/lifecycle/announcements/bing-search-api-retirement).

## Comparison

| Provider | Price / free tier | Pub. date | Content | Storing results |
|---|---|---|---|---|
| Perplexity Search API | $5 / 1k requests (`fast` $1 / 1k), per successful request, no tokens; free tier unverified | `date` omitted when unknown; separate `last_updated` | extracted `snippet` | customer owns Output |
| Tavily | 1k free credits / month; $0.008 / credit (basic 1, advanced 2) | `published_date` beta estimate | content chunks, optional raw content | ToS silent; provider may retain |
| Exa | $4–7 / 1k + $1 / 1k pages per content type; $10 / month credit | estimated creation date | text, highlights | unverified |
| Brave Search API | $5 / 1k; small monthly credit | `page_age` (unverified) | description + extra snippets | prohibits storing/caching results |
| Serper / SerpAPI | cheap Google SERP | SERP dependent | snippet only (we would fetch pages: SSRF surface) | unverified, scraping grey area |
| You.com | $5 / 1k + contents $1 / 1k | unverified | contents API | unverified |
| Jina Search | token based, no fixed per-call price | when available | full page | unverified |

Sources: https://docs.perplexity.ai/getting-started/pricing,
https://docs.perplexity.ai/api-reference/search-post,
https://www.perplexity.ai/hub/legal/perplexity-api-terms-of-service,
https://www.tavily.com/pricing,
https://docs.tavily.com/documentation/api-reference/endpoint/search,
https://exa.ai/pricing, https://brave.com/search/api/,
https://api-dashboard.search.brave.com/documentation/resources/terms-of-service,
https://serper.dev/, https://serpapi.com/pricing, https://jina.ai/reader/.

## Recommendation

**Perplexity Search API** (`POST https://api.perplexity.ai/search`,
Bearer token, plain httpx):

- Fixed known price per request, so the budget can reserve the exact
  cost before every call; failed requests are not billed.
- Publication date is omitted when unknown instead of estimated
  (matches "Never invent unavailable metadata").
- Clearest terms for persisting the evidence used in a debate.
- Extracted snippets: Agora never fetches arbitrary URLs.
- `country=ES`, `search_language_filter`, `search_domain_filter`.
- Gaps: no publisher field (derive from the URL host), snippets are
  excerpts, max 20 results, no verified free tier.

Runner-up: **Tavily** (free tier, richer content; estimated dates must
be labelled as provider estimates; storage terms unclear).

Using either requires the user's explicit authorization, an account and
`.env` credentials. Until then only the fake provider runs.
