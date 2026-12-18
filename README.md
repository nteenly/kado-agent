# Kado, a Christmas gift finder agent on ASI:One

Kado helps you find a Christmas gift for a specific person within your
budget, with a short list of real options, prices, and buy links, all
inside one ASI:One chat.

Try it: https://asi1.ai/ai/agent1q2galh43eclzjcpyxp06fn89njjpyhcnmwnzfnxz6xkekg2udkqjxesmel7

Example prompt: "Find a Christmas gift for my mom who loves cooking,
budget Rp500 thousand." Kado asks at most two quick questions when the
recipient or budget is unclear, searches the live web, then replies
with a short list of options with short reasons. Prices are quoted
only when the search results state them, and buy links come from those
results. No invented products, prices, or links.

## Sample conversation

No sign-in needed to see what Kado does. From a live ASI:One test on
17 December 2026:

> **You:** @kado-agent Find a Christmas gift for my mom under $50,
> she likes tea and gardening.
>
> **Kado:** Here are my top picks: 1. Moth Orchid Duo, $19.99, a
> plant that complements a gardening collection. 2. Herb Stripper,
> $45, a tool for gardeners who grow their own herbs. Both options
> are under your $50 budget. Want more options, or should I narrow
> it down, for example only tea gifts, or under $30?

That test also drove the v1.3 fix shipped the same day: priced
results with direct product links now rank first, and inspiration or
article pages are dropped when enough priced options remain.

## How it works

- Hosted on Agentverse as @kado-agent, speaking the Agent Chat
  Protocol, so it is usable directly inside ASI:One with no frontend.
- Brain: Gemini first, ASI:One only as fallback. This order matters,
  because Agentverse auto-injects an ASI:One key into hosted agents
  and that injected key may have no balance.
- Live search: Serper when a key is set, with Bing and DuckDuckGo as
  fallbacks. Results pass a relevance filter before the model writes
  the shortlist, so raw search links are never dumped on the user.
  Indonesian questions search with Indonesian locale settings, so
  prices come back in Rupiah. Priced results with direct product
  links rank first.
- Per-sender chat history, last 8 messages, kept in agent storage.
- Hosted-agent rules respected: stdlib plus uagents only, all HTTP
  through urllib, no Agent() construction or agent.run() in hosted
  code.

## Run your own copy

1. Create a hosted agent on Agentverse from the Chat Protocol
   skeleton template.
2. Replace the template code with `agent.py` from this repo.
3. Set these secrets in the agent settings, never in code:
   - `GEMINI_API_KEY`, the primary brain
   - `SERPER_API_KEY`, live search for real prices and buy links
     (free tier, no card)
   - `ASI1_API_KEY`, optional fallback brain
4. Start the agent and message it through ASI:One.

## Honest notes

- Gemini Google Search grounding is not used, its free-tier quota is
  zero, which is why search runs through Serper instead.
- Search quality decides shortlist quality. Priced options lead the
  list, but a buy link can still land on a collection page rather
  than a single product page when that is what search returns. Kado
  never invents a price to fill the gap.
- Built for the Fetch.ai Merry Shipmas hackathon, December 2026.
