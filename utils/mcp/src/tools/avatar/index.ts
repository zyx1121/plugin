import { z } from "zod";
import { pushFlag } from "../../core/argv.ts";
import { scriptTool, type ToolboxTool } from "../../core/tool.ts";

const script = "avatar.py";
/** Generation runs through the signed-in `higgsfield` CLI; compositing and encoding need ffmpeg. */
const generate = ["binary:uv", "binary:higgsfield", "binary:ffmpeg", "binary:ffprobe"];
const local = ["binary:uv", "binary:ffmpeg", "binary:ffprobe"];
const envelope = true;

/** Spends generation credits and writes new files; never overwrites anything outside the given folder. */
const spend = { readOnlyHint: false, destructiveHint: false, openWorldHint: true } as const;

const states = z.enum(["idle", "working", "waiting", "sleeping"]);

export const avatarTools: ToolboxTool[] = [
  scriptTool({
    name: "avatar_candidates",
    description:
      "Generate N candidate stills of one character in one art style, plus sheet.png with each at full size and as 48 pt circles, for the owner to pick from. Spends credits; returns the cost.",
    inputSchema: {
      brief: z.string().describe("Who the character is, in one sentence."),
      style: z.string().describe("One art-style sentence, reused for every state later."),
      out_dir: z.string().describe("Folder for c1.png..cN.png and sheet.png."),
      count: z.number().optional().describe("Number of candidates, 1-8. Default: 4."),
      ref: z.string().optional().describe("Path to a reference image of the character."),
    },
    annotations: spend,
    script,
    requires: generate,
    envelope,
    timeoutMs: 900000,
    buildArgs: (input) => {
      const argv = ["candidates"];
      pushFlag(argv, "--brief", input.brief);
      pushFlag(argv, "--style", input.style);
      pushFlag(argv, "--out", input.out_dir);
      pushFlag(argv, "--count", input.count);
      pushFlag(argv, "--ref", input.ref);
      return argv;
    },
  }),
  scriptTool({
    name: "avatar_states",
    description:
      "From the picked still, derive the idle, working, waiting and sleeping stills with the same character, cut out the background, write the bundle manifest and preview.png, and run avatar_check. Spends credits.",
    inputSchema: {
      still: z.string().describe("Path to the picked candidate."),
      bundle: z.string().describe("Bundle folder to create or update."),
      name: z.string().describe("Character name for the manifest."),
      style: z.string().describe("The style sentence used for the candidates."),
      background: z.string().optional().describe("#RRGGBB filled behind the still. Default: #F4F1EA."),
      only: z.array(states).optional().describe("States to make. Default: all 4."),
      pose: z.array(z.string()).optional().describe("Override a pose as state=description."),
    },
    annotations: spend,
    script,
    requires: generate,
    envelope,
    timeoutMs: 900000,
    buildArgs: (input) => {
      const argv = ["states"];
      pushFlag(argv, "--still", input.still);
      pushFlag(argv, "--bundle", input.bundle);
      pushFlag(argv, "--name", input.name);
      pushFlag(argv, "--style", input.style);
      pushFlag(argv, "--background", input.background);
      pushFlag(argv, "--only", input.only?.join(","));
      pushFlag(argv, "--pose", input.pose);
      return argv;
    },
  }),
  scriptTool({
    name: "avatar_loop",
    description:
      "Animate one state's still into a 512 px loop that ends where it starts (first frame = still, eased back at the end), encode under 1 MB and add it to the manifest. One state per call; takes a few minutes. Spends credits.",
    inputSchema: {
      bundle: z.string().describe("Bundle folder."),
      state: states.describe("State to animate."),
      motion: z.string().optional().describe("What moves, overriding the state's default."),
    },
    annotations: spend,
    script,
    requires: generate,
    envelope,
    timeoutMs: 900000,
    buildArgs: (input) => {
      const argv = ["loop"];
      pushFlag(argv, "--bundle", input.bundle);
      pushFlag(argv, "--state", input.state);
      pushFlag(argv, "--motion", input.motion);
      return argv;
    },
  }),
  scriptTool({
    name: "avatar_check",
    description:
      "Check an avatar bundle against its format: sizes, transparent stills, character drift between states, loop seam, first frame vs still, file names and total size. Returns issues; empty means ready to publish.",
    inputSchema: {
      bundle: z.string().describe("Bundle folder."),
    },
    annotations: { readOnlyHint: true, openWorldHint: false },
    script,
    requires: local,
    envelope,
    timeoutMs: 120000,
    buildArgs: (input) => {
      const argv = ["check"];
      pushFlag(argv, "--bundle", input.bundle);
      return argv;
    },
  }),
  scriptTool({
    name: "avatar_publish",
    description:
      "Check a bundle, then hand it to an app that installs avatars over a Unix socket ({\"avatar_set\": path}), such as kilod at /run/kilo/kilo.sock. The app copies it and makes it current.",
    inputSchema: {
      bundle: z.string().describe("Bundle folder."),
      target: z.string().describe("Unix socket path of the app."),
    },
    annotations: { readOnlyHint: false, destructiveHint: false, openWorldHint: false },
    script,
    requires: local,
    envelope,
    timeoutMs: 120000,
    buildArgs: (input) => {
      const argv = ["publish"];
      pushFlag(argv, "--bundle", input.bundle);
      pushFlag(argv, "--target", input.target);
      return argv;
    },
  }),
];
