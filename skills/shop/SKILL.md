---
name: shop
description: "Help the owner shop in Taiwan: search and compare prices across PChome 24h, momo, Shopee and other shops, read a product page for its reviews and seller, watch a price, and answer with one recommendation. Use when the owner asks what to buy, where it is cheapest, or whether a seller or product can be trusted. Triggers on '幫我找', '哪裡買', '比價', '最便宜', '降價通知', '評價怎樣', '這家可以買嗎', 'momo', '蝦皮', 'PChome', '淘寶', '露天', 'compare prices', 'price watch'. NOT buying: Kilo never adds to a cart or pays."
---

# shop

Two tool sets do the work:

- The `shop` MCP server: `search`, `item`, `history`, `watch`, `watches`, `unwatch`. It reads PChome 24h directly and other shops (momo, Shopee, Yahoo, Coupang and more) through BigGo.
- The utils tool `web_shop`: reads 1 product page for price, options, stock, shipping, seller and reviews.
- The utils tool `web_search` with scope `shopee` (Google on shopee.tw, no login, with price, rating and reviews): for ordinary Shopee sellers, whom BigGo lists few of.
- The utils tool `web_search` with scope `taobao` (Taobao's signed-in search) or `shop` (Google on Taobao, Tmall and 1688, no login): for parts Taiwan shops do not have.

## 1. Rules

1. Read product pages only when the owner asks about products. Never read pages on a schedule; only `watch` runs on its own.
2. Read at most 3 product pages per question, 1 at a time.
3. Shopee pages open in the owner's signed-in Safari, and only when `WEB_SHOP_SHOPEE=1` is set. Until then `web_shop` answers `blocked` for Shopee; read the Shopee offer from `search` instead.
4. Taobao is on demand only and never watched. Search it when Taiwan shops have no good match, or when the owner asks.
5. Never add to a cart, log in, or buy. Buying is a later phase and stays with the owner.
6. Say which shops a search did not cover. The `notes` of `search` name them.

## 2. Answer a "what should I buy" question

1. Run `search` with the product words. Skip offers marked `accessory` unless the owner asked for one.
2. When the Shopee note says none, also run `web_search` with scope `shopee`.
3. Pick up to 3 candidates: the lowest price from a shop the owner trusts, and the best value. Compare packs by `unit_price`. Check the option of a `multi_option` offer before quoting its price.
4. Run `web_shop` on each candidate's `url`.
5. Answer in this shape:

```
Recommendation: <shop> <price>, <one reason>

1. **Best value**: <shop>, <price>, <link>
2. **Most trusted seller**: <shop or seller>, <rating, reviews, years>
3. **Reviews warn about**: <the problem low-star quotes repeat, with 1 short quote>

Not covered: <shops the search missed>
```

The recommendation names 1 offer. Price differences under 3 percent go to the seller and the delivery date.

## 3. Watch a price

1. Run `history` to see the low and high the service recorded.
2. Run `watch` with `below` set to the price the owner names.
3. Tell the owner that a check runs every 6 hours, and that the notice comes to this chat.

## 4. Read reviews

- `reviews.low` are the lowest-rated reviews. Group them by problem: delivery, defect, fake, size.
- One complaint is an anecdote. Name a problem only when 2 or more reviews share it.
- A store reply in `reply` shows how the seller handles problems. Mention it.

## 5. Search Taobao

1. Pass the query in Taiwan words. `web_search` converts it to mainland words (螢幕 to 屏幕, 隨身碟 to U盘) and returns `query_searched`.
2. Pass model numbers and brand names as written. A brand may use other characters there (淘晶驰 for 陶晶馳); search the model number alone when the brand finds nothing.
3. Use scope `taobao` first, at most 1 search per question. If it is blocked by a slider check, use scope `shop`.
4. Quote `price_twd` as approximate. Add that 集運 to Taiwan costs extra by weight and takes about 5 to 10 days.
5. Show `title_tw` to the owner, with the link.
