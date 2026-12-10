---
id: swift-layout-metrics
engine: grep
files: ["**/{Chat,Shared,Components,Common}/**/*.swift", "**/Sources/ZyxUI/**/*.swift"]
exclude: ["**/Platform/**", "**/*Metrics.swift", "**/Tokens.swift", "**/Tests/**", "**/*Tests.swift"]
pattern: '#if os\(|userInterfaceIdiom|\b(width|height|maxWidth|maxHeight|minWidth|minHeight|idealWidth|idealHeight|spacing|cornerRadius): ([2-9]|[1-9]\d)|\.padding\((\.[a-zA-Z]+, )?-?([2-9]|[1-9]\d)|\.system\(size: [1-9]'
source: Loki, 2026-12-10 (the iPhone's bottom gap, bubble width and field height leaked onto the Mac; zyx-tw/app#195)
---

A shared SwiftUI view draws on the iPhone, the iPad and the Mac, so it holds
no layout number and no platform check of its own. Sizes, gaps, widths and
type sizes come from one metrics type that lists the value per platform
(`ChatMetrics` in zyx-tw/app) or from the ZyxUI tokens. The metrics type sits
in a `Platform/` folder or a file named `*Metrics.swift`, which this rule
skips. A readable width, about 36 CJK characters, is one of those metrics.

## Bad

`Color.clear.frame(height: 24)` or `#if os(iOS)` inside `Chat/ChatBubble.swift`

## Good

`Color.clear.frame(height: ChatMetrics.end)`, with the iPhone, iPad and Mac
values in `Chat/Platform/ChatMetrics.swift`
