---
name: apple-app
description: "Build and iterate on native iOS, iPadOS and macOS apps (SwiftUI): where it runs, which tools to use, and the fast feedback loop with previews, hot reload and agent-driven simulator checks. Use when starting, changing or verifying an Apple platform app. Triggers on 'iOS app', 'macOS app', 'SwiftUI', 'Xcode', '模擬器', 'simulator', 'hot reload', '熱重載', '#Preview', 'xcodebuild', 'TestFlight', '裝到 iPhone'. NOT web pages or demos，那是 task-web. NOT what a screen shows or cuts，那是 simple-first."
---

# Apple App

Native app work is split between 2 Macs, the exception to "build and test on
the sandbox":

- The lab Mac Studio's CI runner (`zyx-macos`) builds, tests and runs every
  simulator: push the branch and read the CI jobs and their screenshots.
- The MacBook keeps Xcode for what needs the person's own Mac: signing, an
  install on the real iPhone or Watch, and installing the Mac app. It keeps
  no simulator runtime and no simulators (zyx-tw/app#377). A task's build
  files there go in the folder `kilo-workbench path` gives, and leave with
  the task.

## Tools

Apple's tools come first. Community tools are allowed when they are widely
used and clearly better at a job Apple's tools do not cover.

| Job | Tool |
| --- | --- |
| Project file | `xcodegen` from a `project.yml`; the `.xcodeproj` is generated and gitignored |
| Build, run, screenshot, tap, LLDB | MobileBuildMCP (MCP server, `getsentry/MobileBuildMCP`) |
| Render a SwiftUI preview to an image | Xcode MCP (`xcrun mcpbridge`), tool `RenderPreview` |
| Hot reload while the app runs | InjectionNext (`johnno1962/InjectionNext`) |
| Install on a device | `xcodebuild -allowProvisioningUpdates`, then `xcrun devicectl device install app` |
| Release | App Store Connect API, TestFlight |

### MobileBuildMCP

Installed with Homebrew and added at user scope. It loads only the tool
groups named in `MOBILEBUILDMCP_ENABLED_WORKFLOWS`. The default is
`simulator` alone, so the user config sets
`simulator,macos,device,ui-automation,debugging,project-discovery`.
`MOBILEBUILDMCP_SENTRY_DISABLED=true` turns off its error telemetry.

- `build_run_sim`, `build_run_macos`, `build_run_device`: build, install and launch.
- `snapshot_ui` returns the view tree with element refs; `tap` acts on a ref.
  Prefer this over pixel clicks.
- `screenshot` is for checking the look, after the tree check passes.

Check the live tool names with `/mcp` before you rely on them; they change
between releases.

### Xcode MCP

`xcrun mcpbridge` talks to the running Xcode. It sees tools only when Xcode
has the project open and Intelligence is on in Xcode settings. It may be
disabled per project; re-enable it with `/mcp`.

### InjectionNext

The successor to InjectionIII. Pick it over InjectionIII because it:

- is added as a Swift package, with no bundle-loading code in the app;
- injects on a physical device, not only the simulator and macOS;
- recompiles only the saved file, from Xcode's own build commands;
- ships an MCP server (2.0.1+) that screenshots the app and replays touches.

Setup, once per project:

1. Download the app from the GitHub releases into `/Applications`.
2. Quit Xcode, open InjectionNext, and use its menu item `Launch Xcode`.
3. Add the InjectionNext package to the app target.
4. Add `-Xlinker` and `-interposable` to Other Linker Flags, Debug only.
5. Add the Inject or HotSwiftUI package, or run the menu item `Prepare SwiftUI`.

The menu bar icon turns orange once the app connects. Saving a file then
swaps the new function bodies into the running app. It cannot add stored
properties, change signatures or reorder methods: relaunch for those.

## The loop

1. Give every screen a `#Preview` with realistic sample data.
2. While designing, render previews with `RenderPreview`. No simulator is needed.
3. When the person wants to watch live, run the app with InjectionNext attached.
4. Before reporting, run the real app in a simulator on CI's Mac (a CI step,
   or a workflow started by hand): walk the changed flow, then keep one
   screenshot as an artifact. MobileBuildMCP drives a simulator only where
   one exists, which is not the MacBook.
5. For camera, photos, notifications or anything hardware-bound, install on the iPhone.

A macOS app never needs a simulator. Previews and the app run on the Mac.

## One view, several platforms

A view shared by the iPhone, the iPad and the Mac is checked on each of them.
alint enforces the first 2 checks (`swift-layout-metrics`, `ime-enter-guard`).

1. No layout number and no `#if os` inside a shared view. Sizes, gaps,
   widths and type sizes come from 1 metrics type with a value per platform,
   or from the ZyxUI tokens.
2. Running text stops at a readable width, about 36 CJK characters, on any
   window size. A bubble never stretches to the Mac window.
3. Each input is handled on purpose: touch targets and safe areas on the
   phone, pointer hover and keyboard shortcuts on the Mac.
4. A growing field follows marked text while an input method composes
   (`setMarkedText`), and Enter that confirms a candidate never sends.
5. Before reporting, take 1 screenshot per platform, and test composition
   with a unit test on marked text.

## Simulators

Simulators run only on CI's Mac. Do not download a runtime to the MacBook
(`xcodebuild -downloadPlatform iOS`): a runtime takes about 20 GB, and the
MacBook was cleared of them on purpose. A script that needs a simulator
says so and points at the CI workflow that runs it.

Permission prompts in the simulator (Photos and others) do not always accept
`simctl privacy grant`. Answer them through `snapshot_ui` and `tap`.

## Signing

Use the paid Developer Program team. Its id is in the keychain item
`kilo/apple-mapkit-meta`. The personal team cannot sign for devices or
TestFlight. Device installs need Developer Mode on the phone and the current
program license agreement accepted at developer.apple.com.

## Screen automation outside the simulator

When you must click a macOS window directly, capture it by window id
(`screencapture -l <id>`). Confirm the window is on the current Space first,
or the click lands in whatever the person is using.

## Permissions only the person can grant

Touch ID, passkeys and macOS privacy permissions (Screen Recording,
Accessibility) have no API by design. Only the person can grant them, so make
each one a one-time step.

1. Sign every Mac build the person installs with the same Developer ID, bundle
   id and install path. macOS keys these permissions to the code signature; a
   new signature looks like a new app and the permissions are gone.
2. After a grant, rebuild and reinstall twice, and check the permissions still
   hold, before you report the signing as done.
3. When you must ask, open the exact settings pane for them instead of
   describing the path, for example
   `open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"`
   (`Privacy_ScreenCapture` for Screen Recording).
4. Ask for every permission a test needs in one message, not one at a time.

## CI on macOS

Linux jobs run on the org's own runners. Jobs that need Xcode run on the lab
Mac Studio, never on the MacBook:

- One `tart` VM per job, cloned from a `cirruslabs/macos-image-templates`
  Xcode image and deleted after the job. No Apple ID is needed: the image
  already holds Xcode.
- Build caches (DerivedData, SwiftPM, Homebrew) live on the host and are
  mounted into the VM, so a fresh VM still builds warm.
- At most 1 job at a time: other services share that Mac.

## TestFlight external testing

An internal group reaches only App Store Connect users. People outside the
team need an external group, and its first build goes through Beta App Review.
Do every step through the App Store Connect API; none needs the web page.

Before the first submission:

1. The app deletes its own account in-app (App Review Guideline 5.1.1(v))
   whenever it lets someone sign up.
2. The app's site serves a privacy policy and terms, written from what the
   server actually stores and which third parties it calls.
3. `betaAppLocalizations`: description, feedback email, marketing URL and
   privacy policy URL.
4. `betaAppReviewDetails`: contact first and last name, email and phone (the
   API refuses the record without a phone in `+<country><number>` form), a
   demo account or `demoAccountRequired: false`, and notes.
5. The notes tell the reviewer how to reach the features. An invite-only app
   that shows an empty screen after sign-in gets Guideline 2.1 rejections:
   give the reviewer a way in, such as a demo account or a sample space.
6. Each build answers export compliance (`usesNonExemptEncryption`), or it
   stays "Missing Compliance".

Then create the external group (`betaGroups`, `isInternalGroup` false), add
the build to it, and submit it (`betaAppReviewSubmissions`). Submitting is an
outward action: ask the owner first. Later builds of the same version usually
skip review.
