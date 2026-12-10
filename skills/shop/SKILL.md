---
name: shop
description: "Help the owner shop in Taiwan: search and compare prices across PChome 24h, momo, Shopee and other shops, read a product page for its reviews and seller, watch a price, and answer with one recommendation. Use when the owner asks what to buy, where it is cheapest, or whether a seller or product can be trusted. Triggers on '幫我找', '哪裡買', '比價', '最便宜', '降價通知', '評價怎樣', '這家可以買嗎', 'momo', '蝦皮', 'PChome', 'compare prices', 'price watch'. NOT Taobao or Tmall search; that's web_search scope taobao. NOT buying: Kilo never adds to a cart or pays."
---

# shop

Two tool sets do the work:

- The `shop` MCP server: `search`, `item`, `history`, `watch`, `watches`, `unwatch`. It reads PChome 24h directly and other shops (momo, Shopee, Yahoo, Coupang and more) through BigGo.
- The utils tool `web_shop`: reads 1 product page for price, options, stock, shipping, seller and reviews.

## 1. Rules

1. Read product pages only when the owner asks about products. Never read pages on a schedule; only `watch` runs on its own.
2. Read at most 3 product pages per question, 1 at a time.
3. Shopee pages open in the owner's signed-in Safari. Read 1 Shopee page per question unless the owner asks for more.
4. Never add to a cart, log in, or buy. Buying is a later phase and stays with the owner.
5. Say which shops a search did not cover. The `notes` of `search` name them.

## 2. Answer a "what should I buy" question

1. Run `search` with the product words. Add `min_price` to drop accessories.
2. Pick up to 3 candidates: the lowest price from a shop the owner trusts, and the best value.
3. Run `web_shop` on each candidate's `url`.
4. Answer in this shape:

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
