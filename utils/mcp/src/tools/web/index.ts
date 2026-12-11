import { z } from "zod";
import { pushFlag, pushPos } from "../../core/argv.ts";
import { scriptTool, type ToolboxTool } from "../../core/tool.ts";

const script = "web.py";
/**
 * The browser runs on one host (Chrome under Xvfb on the NYCU network). On that
 * host the script drives it directly; elsewhere it reaches it over `ssh kilo`.
 * Whether the browser host answers is a runtime question, so the only static
 * requirement is the uv runtime; a host that cannot reach the browser gets a
 * clear error from the tool itself.
 */
const requires = ["binary:uv"];
const envelope = true;

const web = { readOnlyHint: true, openWorldHint: true } as const;
/** Saves a file under ~/Downloads/papers (or out=); never edits existing files. */
const save = { readOnlyHint: false, destructiveHint: false, openWorldHint: true } as const;

export const webTools: ToolboxTool[] = [
  scriptTool({
    name: "web_search",
    description:
      "Search Google, or Taobao itself, in a real browser. scope=shopee: Shopee listings with TWD price and rating. scope=taobao or shop: Taiwan words go out in mainland words (螢幕 to 屏幕), prices in CNY with approximate TWD. Pass model numbers and brands as written.",
    inputSchema: {
      query: z.string().describe("Search words."),
      scope: z
        .enum(["web", "taobao", "shop", "shopee"])
        .optional()
        .describe("web (default); taobao for Taobao's own signed-in search; shop for Google limited to Taobao, Tmall and 1688 (no login); shopee for Google limited to shopee.tw (no login). Taobao shows a slider CAPTCHA after many pages in a row."),
      limit: z.number().optional().describe("Maximum results. Default: 10."),
      lang: z.string().optional().describe("Google interface language (hl). Default: zh-TW."),
      sort: z
        .enum(["default", "sales", "price-asc", "price-desc"])
        .optional()
        .describe("scope=taobao only. Default: default (Taobao's ranking)."),
    },
    annotations: web,
    script,
    requires,
    envelope,
    timeoutMs: 90000,
    buildArgs: (input) => {
      const argv = ["search"];
      pushPos(argv, input.query);
      pushFlag(argv, "--scope", input.scope);
      pushFlag(argv, "--limit", input.limit);
      pushFlag(argv, "--lang", input.lang);
      pushFlag(argv, "--sort", input.sort);
      return argv;
    },
  }),
  scriptTool({
    name: "web_read",
    description:
      "Open a URL in a real browser and return its visible text. Use when the built-in fetch is blocked (Cloudflare, JavaScript, login). A Taobao or Tmall item URL also returns taobao: options, price and stock per option (sku), parameters, shop and shipping. blocked is set on a human check or login page.",
    inputSchema: {
      url: z.string().describe("Page URL."),
      max_chars: z.number().optional().describe("Maximum characters of text. Default: 20000."),
      wait_ms: z.number().optional().describe("Extra wait after load for slow client-side pages. Default: 0."),
    },
    annotations: web,
    script,
    requires,
    envelope,
    timeoutMs: 120000,
    truncationHint: "lower max_chars",
    buildArgs: (input) => {
      const argv = ["read"];
      pushPos(argv, input.url);
      pushFlag(argv, "--max-chars", input.max_chars);
      pushFlag(argv, "--wait-ms", input.wait_ms);
      return argv;
    },
  }),
  scriptTool({
    name: "web_get_paper",
    description:
      "Save a paper's full text from a DOI or article URL: open access first, then the Elsevier API (10.1016, saved as .txt), then the publisher site in a browser on the NYCU network (IEEE, ACM, Springer). Returns the file path; read a PDF with pdf_extract_text.",
    inputSchema: {
      target: z.string().describe("DOI, doi.org link, or article page URL."),
      out: z.string().optional().describe("Output path. Default: ~/Downloads/papers/<doi>.pdf (or .txt for Elsevier)."),
    },
    annotations: save,
    script,
    requires,
    envelope,
    timeoutMs: 180000,
    buildArgs: (input) => {
      const argv = ["paper"];
      pushPos(argv, input.target);
      pushFlag(argv, "--out", input.out);
      return argv;
    },
  }),
  scriptTool({
    name: "web_shop",
    description:
      "Read 1 product page on momo, PChome 24h, Shopee, Taobao or Tmall: price, options, stock, shipping, seller, reviews with recent and low-star quotes. Only when the owner asks; URLs from the shop MCP search. Shopee uses the owner's Safari, off unless WEB_SHOP_SHOPEE=1. Never buys.",
    inputSchema: {
      url: z.string().describe("Product URL on momo, PChome 24h, Shopee, Taobao or Tmall."),
    },
    annotations: web,
    script,
    requires,
    envelope,
    timeoutMs: 180000,
    buildArgs: (input) => {
      const argv = ["shop"];
      pushPos(argv, input.url);
      return argv;
    },
  }),
];
