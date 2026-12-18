"""Kado - Christmas gift finder agent for Agentverse hosted environment.

Hosted rules: no Agent() instance (platform provides `agent`), no agent.run(),
stdlib + uagents only. All HTTP via urllib.

Secrets (set in the Agentverse UI, never hardcode):
  GEMINI_API_KEY  - Gemini free tier key (primary brain)
  SERPER_API_KEY  - strongly recommended, free tier live search results
  ASI1_API_KEY    - optional, used as brain instead when present and funded

v1.1 notes (2026-12-13, after first live test):
- Gemini Google Search grounding returns 429 RESOURCE_EXHAUSTED on the free
  tier (quota is effectively zero), so grounding is no longer the primary
  path. Live search runs through Serper when keyed, else Bing/DuckDuckGo
  scraping with a relevance filter.
- Gemini calls use the native generateContent endpoint. The OpenAI-compatible
  endpoint failed with the new AI Studio key in the first live test.
- Raw search results are never dumped to the user. When search returns junk
  or nothing, Kado answers with gift ideas plus marketplace search links and
  labels prices as estimates to check, instead of irrelevant links.

Flow: user describes recipient + occasion + budget. Kado asks up to two
quick clarifying questions when key details are missing, then searches the
live web and returns a shortlist of real options with prices taken only
from search results, plus buy links.
"""

import base64
import html as html_lib
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from uuid import uuid4

from uagents import Context, Protocol
from uagents_core.contrib.protocols.chat import (
    ChatAcknowledgement,
    ChatMessage,
    TextContent,
    chat_protocol_spec,
)

GEMINI_KEY = os.environ.get("GEMINI_API_KEY", "")
ASI1_KEY = os.environ.get("ASI1_API_KEY", "")
SERPER_KEY = os.environ.get("SERPER_API_KEY", "")

GEMINI_MODELS = ["gemini-3.5-flash-lite", "gemini-3-flash-preview"]

SYSTEM_PROMPT = (
    "You are Kado, a Christmas gift finder people hire inside ASI:One chat. "
    "Your job: find the right gift for a specific person within a budget. "
    "Be warm, concise, and practical. Reply in the language the user used. "
    "Rules you never break: when search results are given, only recommend "
    "products that appear in them and quote prices only when a result states "
    "them; always include the buy link for each option; never invent a "
    "product, price, or link."
)


def gemini_native(messages, max_tokens=900):
    """Native Gemini generateContent call. Raises on failure of all models."""
    system = ""
    contents = []
    for m in messages:
        if m["role"] == "system":
            system += m["content"] + "\n"
        else:
            role = "model" if m["role"] == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": m["content"]}]})
    payload_obj = {
        "contents": contents,
        "generationConfig": {"maxOutputTokens": max_tokens},
    }
    if system.strip():
        payload_obj["systemInstruction"] = {"parts": [{"text": system.strip()}]}
    payload = json.dumps(payload_obj).encode("utf-8")
    last_err = None
    for model in GEMINI_MODELS:
        req = urllib.request.Request(
            "https://generativelanguage.googleapis.com/v1beta/models/"
            + model
            + ":generateContent",
            data=payload,
            headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            candidate = (data.get("candidates") or [{}])[0]
            parts = candidate.get("content", {}).get("parts", [])
            text = "".join(p.get("text", "") for p in parts).strip()
            if text:
                return text
            last_err = RuntimeError(f"empty reply from {model}")
        except Exception as err:
            last_err = err
    raise last_err or RuntimeError("Gemini call failed")


def llm_chat(messages, max_tokens=900):
    """Chat call via urllib. Gemini first, ASI:One only as fallback.

    Agentverse injects an ASI1_API_KEY into hosted agents automatically;
    in the first live tests that injected key returned 401 Unauthorized
    (no funded balance), so it must never take priority over Gemini.
    """
    if GEMINI_KEY:
        return gemini_native(messages, max_tokens)
    payload = json.dumps(
        {"model": "asi1-mini", "messages": messages, "max_tokens": max_tokens}
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.asi1.ai/v1/chat/completions",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + ASI1_KEY,
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"].strip()


def clean_html(text):
    return html_lib.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def serper_search(query, limit=8):
    indonesian = bool(re.search(r"\b(hadiah|natal|ibu|ayah|istri|suami|buat|beli|harga|ribu|juta)\b", query.lower()))
    body = {"q": query, "num": limit}
    if indonesian:
        body.update({"gl": "id", "hl": "id"})
    payload = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        "https://google.serper.dev/search",
        data=payload,
        headers={"Content-Type": "application/json", "X-API-KEY": SERPER_KEY},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    results = []
    for item in data.get("organic", [])[:limit]:
        if item.get("link"):
            results.append(
                {
                    "title": item.get("title", ""),
                    "url": item["link"],
                    "snippet": item.get("snippet", ""),
                }
            )
    for item in data.get("shopping", [])[:8]:
        if item.get("link"):
            price = item.get("price", "")
            results.append(
                {
                    "title": item.get("title", ""),
                    "url": item["link"],
                    "snippet": ("Price: " + price) if price else "",
                }
            )
    return results


def bing_search(query, limit=8):
    url = "https://www.bing.com/search?q=" + urllib.parse.quote_plus(query)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
            "Accept-Language": "id-ID,id;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        page = resp.read().decode("utf-8", "ignore")
    results = []
    for block in re.split(r'class="b_algo"', page)[1:]:
        link = re.search(
            r'<h2[^>]*>\s*<a[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S
        )
        snip = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        if not link:
            continue
        href = link.group(1).replace("&amp;", "&")
        m = re.search(r"[?&]u=a1([^&]+)", href)
        if m:
            raw = m.group(1)
            raw += "=" * (-len(raw) % 4)
            try:
                href = base64.urlsafe_b64decode(raw).decode("utf-8", "ignore")
            except Exception:
                pass
        title = clean_html(link.group(2))
        snippet = clean_html(snip.group(1)) if snip else ""
        if title and href.startswith("http"):
            results.append({"title": title, "url": href, "snippet": snippet})
        if len(results) >= limit:
            break
    return results


def duckduckgo_search(query, limit=8):
    url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote_plus(query)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120 Safari/537.36"
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        page = resp.read().decode("utf-8", "ignore")
    results = []
    for block in re.split(r'class="result[\s"]', page)[1:]:
        link = re.search(
            r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, re.S
        )
        snip = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', block, re.S)
        if not link:
            continue
        href = link.group(1)
        m = re.search(r"uddg=([^&]+)", href)
        if m:
            href = urllib.parse.unquote(m.group(1))
        title = clean_html(link.group(2))
        snippet = clean_html(snip.group(1)) if snip else ""
        if title and href.startswith("http"):
            results.append({"title": title, "url": href, "snippet": snippet})
        if len(results) >= limit:
            break
    return results


SHOP_HINTS = (
    "hadiah", "gift", "beli", "buy", "harga", "price", "rp", "tokopedia",
    "shopee", "lazada", "blibli", "amazon", "etsy", "shop", "store",
    "natal", "christmas", "kado", "present",
)



PRICE_RE = re.compile(r"(rp\s*[\d.,]+|idr\s*[\d.,]+|\$\s*[\d.,]+|[\d.,]+\s*(ribu|juta))", re.I)
NON_PRODUCT_HINTS = (
    "inspiration", "inspirasi", "blog", "article", "artikel", "panduan",
    "rekomendasi", "gift-guide", "gift guide", "ide-hadiah", "ideas",
)

def has_price(result):
    return bool(PRICE_RE.search(result["title"] + " " + result["snippet"]))

def rank_results(results):
    """Priced direct product pages first; inspiration/list pages last.

    2026-12-16 live test returned only 2 items and led with a no-price
    inspiration page. Shopping results and priced organic results must
    outrank that, and non-product pages are dropped when at least three
    priced options exist.
    """
    def score(r):
        hay = (r["title"] + " " + r["url"]).lower()
        value = 0
        if has_price(r):
            value += 4
        if any(h in hay for h in NON_PRODUCT_HINTS):
            value -= 5
        if any(h in r["url"].lower() for h in ("tokopedia", "shopee", "lazada", "blibli", "amazon", "/product", "/p/")):
            value += 2
        return value
    ranked = sorted(results, key=score, reverse=True)
    priced = [r for r in ranked if has_price(r)]
    if len(priced) >= 3:
        ranked = [r for r in ranked if not any(h in (r["title"]+" "+r["url"]).lower() for h in NON_PRODUCT_HINTS)]
    return ranked

def relevant(results, query):
    """Keep results that look like gift/shopping pages or match query words.

    Scraped search pages sometimes return unrelated trending links (the first
    live test returned royal.uk history pages). Those must never reach users.
    """
    words = {w for w in re.findall(r"[a-z]{4,}", query.lower())}
    kept = []
    for r in results:
        hay = (r["title"] + " " + r["snippet"] + " " + r["url"]).lower()
        if any(h in hay for h in SHOP_HINTS) or len(words & set(re.findall(r"[a-z]{4,}", hay))) >= 2:
            kept.append(r)
    return kept


def web_search(query, limit=8):
    """Search chain: Serper (keyed) -> DuckDuckGo -> Bing. First relevant wins."""
    attempts = []
    if SERPER_KEY:
        attempts.append(serper_search)
    attempts.extend([duckduckgo_search, bing_search])
    for attempt in attempts:
        try:
            results = rank_results(relevant(attempt(query, limit), query))
        except Exception:
            results = []
        if len(results) >= 3:
            return results
    return []


def build_query(text):
    cleaned = re.sub(r"@\S+", "", text).strip()
    if re.search(r"\b(buat|istri|suami|hadiah|natal|ribu|juta)\b", cleaned.lower()):
        return cleaned + " hadiah beli harga"
    return cleaned + " gift buy price"


def marketplace_links(text):
    q = urllib.parse.quote_plus(re.sub(r"@\S+", "", text).strip()[:80])
    return (
        "\n\nSearch these directly:\n"
        f"- Tokopedia: https://www.tokopedia.com/search?st=product&q={q}\n"
        f"- Shopee: https://shopee.co.id/search?keyword={q}\n"
        f"- Amazon: https://www.amazon.com/s?k={q}"
    )


def looks_like_gift_request(text):
    t = text.lower()
    hints = (
        "gift", "present", "kado", "hadiah", "christmas", "natal",
        "birthday", "ulang tahun", "budget", "for my", "buat",
    )
    return any(h in t for h in hints)


def missing_details(text):
    t = text.lower()
    has_budget = bool(
        re.search(r"(\$|usd|rp|idr|budget|anggaran)\s*[\d.,]+", t)
        or re.search(r"[\d.,]+\s*(ribu|rb|juta|jt|k|dollars?)\b", t)
    )
    has_person = bool(
        re.search(
            r"(dad|mom|mother|father|wife|husband|girlfriend|boyfriend|"
            r"friend|sister|brother|daughter|son|kid|child|ayah|ibu|istri|"
            r"suami|teman|kakak|adik|anak|pacar)",
            t,
        )
    )
    return has_budget, has_person


async def reply(ctx, sender, text):
    msg = ChatMessage(
        timestamp=datetime.now(timezone.utc),
        msg_id=uuid4(),
        content=[TextContent(type="text", text=text)],
    )
    await ctx.send(sender, msg)


protocol = Protocol(spec=chat_protocol_spec)


@protocol.on_message(ChatAcknowledgement)
async def on_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    ctx.logger.info(f"Acknowledgement from {sender}")


@protocol.on_message(ChatMessage)
async def on_chat(ctx: Context, sender: str, msg: ChatMessage):
    text = ""
    for item in msg.content:
        if isinstance(item, TextContent):
            text += item.text
    text = text.strip()
    ctx.logger.info(f"Kado got message from {sender}: {text[:120]}")

    # Acknowledge first so ASI:One shows the message was received.
    ack = ChatAcknowledgement(
        timestamp=datetime.now(timezone.utc),
        acknowledged_msg_id=msg.msg_id,
    )
    await ctx.send(sender, ack)

    if not text:
        await reply(
            ctx,
            sender,
            "Hi, I am Kado. Tell me who the gift is for, the occasion, and "
            "your budget, and I will find real options with prices and buy links.",
        )
        return

    # Conversation memory per sender, kept in agent storage.
    history = ctx.storage.get(sender) or []
    history.append({"role": "user", "content": text})
    history = history[-8:]

    has_budget, has_person = missing_details(text)
    already_asked = ctx.storage.get(sender + ":asked") or False

    # One round of clarifying questions when the request is too thin.
    if looks_like_gift_request(text) and not (has_budget and has_person) and not already_asked:
        ctx.storage.set(sender + ":asked", True)
        ctx.storage.set(sender, history)
        try:
            question = llm_chat(
                [{"role": "system", "content": SYSTEM_PROMPT}]
                + history
                + [
                    {
                        "role": "user",
                        "content": "Ask me at most two short questions that would "
                        "most improve the gift shortlist (for example budget, "
                        "age, interests, or things to avoid). Nothing else.",
                    }
                ],
                max_tokens=200,
            )
        except Exception as err:
            ctx.logger.info(f"LLM clarify failed: {err}")
            question = (
                "Happy to help. Two quick things: what is your budget, and "
                "what does this person enjoy or already have plenty of?"
            )
        await reply(ctx, sender, question)
        return

    # Search the live web, then shortlist strictly from the results.
    ctx.storage.set(sender + ":asked", False)
    results = []
    try:
        results = web_search(build_query(text))
    except Exception as err:
        ctx.logger.info(f"Search failed: {err}")

    if results:
        results_text = "\n".join(
            f"{i + 1}. {r['title']}\n   {r['snippet']}\n   Link: {r['url']}"
            for i, r in enumerate(results)
        )
        prompt = (
            "Here are live search results:\n\n"
            + results_text
            + "\n\nBuild a shortlist of 3 to 5 gift options from these "
            "results only. For each: name, price if a result states it "
            "(otherwise say price to check at the link), one line on why "
            "it fits this person, and the buy link. Skip any result that "
            "is not a gift or product page. End by asking if they want a "
            "cheaper alternative, something more personal, or a gift for "
            "someone else."
        )
    else:
        # No trustworthy live results: ideas from the model, prices clearly
        # labelled as estimates, plus marketplace search links appended below.
        prompt = (
            "Live search returned nothing usable this time. Suggest 3 to 5 "
            "specific gift ideas that fit this person and budget. For each: "
            "the idea, a rough price range clearly labelled as an estimate "
            "to check, and one line on why it fits. Do not invent product "
            "links. End by asking if they want a cheaper alternative, "
            "something more personal, or a gift for someone else."
        )

    try:
        answer = llm_chat(
            [{"role": "system", "content": SYSTEM_PROMPT}]
            + history
            + [{"role": "user", "content": prompt}],
            max_tokens=1100,
        )
        if not results:
            answer += marketplace_links(text)
    except Exception as err:
        ctx.logger.info(f"LLM shortlist failed: {err}")
        answer = (
            "Sorry, my gift brain hiccuped just now. Send the request once "
            "more and I will try again right away."
        )

    history.append({"role": "assistant", "content": answer})
    ctx.storage.set(sender, history[-8:])
    await reply(ctx, sender, answer)


agent.include(protocol, publish_manifest=True)


@agent.on_event("startup")
async def startup(ctx: Context):
    brain = "Gemini" if GEMINI_KEY else "ASI:One"
    ctx.logger.info(
        f"Kado v1.3 candidate started at {ctx.agent.address}, brain: {brain}, "
        f"gemini_key: {'set' if GEMINI_KEY else 'MISSING'}, "
        f"serper_key: {'set' if SERPER_KEY else 'not set'}"
    )
