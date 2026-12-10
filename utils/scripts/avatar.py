#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["typer", "rich", "pillow", "numpy"]
# ///
"""Character avatar toolbox: candidates, state stills, looping clips, bundle check, publish.

Generation goes through the `higgsfield` CLI (signed in once per host). Every
local step (compositing, background colour, loop seam, encoding, validation)
happens here, so the bundle that comes out always matches the format in
skills/avatar/BUNDLE.md.

Bundle = one folder:

    manifest.json   {"v": 1, "name", "style", "background", "states": {...}}
    idle.png        1024x1024 RGBA, transparent background
    idle.mp4        512x512 H.264, no audio, 2-4 s, <= 1 MB, background baked in
    ...

Measured on 2026-12-10 (nano_banana_flash + image_background_remover +
kling_o3_flf): a derived state still keeps the character; a first = last frame
loop ends 2/255 away from its start; the background drifts about 4/255.
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path

_sys.path[:] = [p for p in _sys.path if _Path(p).resolve() != _Path(__file__).resolve().parent]
_LIB = str(_Path(__file__).resolve().parent.parent / "lib")
if _LIB not in _sys.path:
    _sys.path.insert(0, _LIB)

import json
import re
import socket
import subprocess
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Optional

import numpy as np
import typer
from PIL import Image, ImageDraw

from _envelope import emit, fail  # noqa: E402

app = typer.Typer(
    rich_markup_mode=None,
    no_args_is_help=True,
    add_completion=False,
    help="Character avatar toolbox: candidates, states, loops, check, publish.",
)

STATES = ["idle", "working", "waiting", "sleeping"]
NAME_RE = re.compile(r"^[a-z0-9-]+\.(png|mp4)$")
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
STILL = 1024
LOOP = 512
LOOP_MAX_BYTES = 1_000_000
BUNDLE_MAX_BYTES = 8_000_000

IMAGE_MODEL = "nano_banana_flash"
CUTOUT_MODEL = "image_background_remover"
LOOP_MODEL = "kling_o3_flf"

FRAMING = (
    "Head and shoulders, front view, centered, the character fills the middle 70% of a square frame. "
    "Big simple shapes and strong contrast so it still reads as a 48 pixel circle. "
    "Plain solid light gray background, no text, no border, no props outside the character."
)

# What changes per state. Everything else must stay identical to the chosen still.
STATE_POSE = {
    "working": "focused, eyes looking slightly down as if reading or typing, small determined expression",
    "waiting": "looking straight at the viewer, eyebrows raised, attentive and patient expression, head tilted a little",
    "sleeping": "asleep, eyes closed as two curved lines, head tilted slightly, a small letter z beside the head",
}

STATE_MOTION = {
    "idle": "breathes slowly and blinks once",
    "working": "nods slightly in a steady rhythm while concentrating, eyes move a little as if reading",
    "waiting": "blinks, sways gently from side to side, keeps looking at the viewer",
    "sleeping": "breathes slowly and deeply with eyes closed, the small z floats up a little and back",
}


# ---------- higgsfield ----------


def _hf(args: list[str], timeout: int = 900) -> Any:
    try:
        proc = subprocess.run(["higgsfield", *args, "--json"], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        fail("higgsfield CLI not found", hint="install it and run `higgsfield auth login` once")
    except subprocess.TimeoutExpired:
        fail(f"higgsfield {args[0]} {args[1]} timed out after {timeout}s", hint="check `higgsfield generate list` for the job")
    if proc.returncode != 0:
        fail("higgsfield call failed", why=(proc.stderr or proc.stdout).strip()[-600:], hint="run `higgsfield account status`; on 'not_enough_credits' top up or wait")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        fail("higgsfield returned non-JSON output", why=proc.stdout[-400:])


def _cost(model: str, args: list[str]) -> float:
    proc = subprocess.run(["higgsfield", "generate", "cost", model, *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)
    m = re.search(r"([0-9.]+)\s+credits", proc.stdout + proc.stderr)
    return float(m.group(1)) if m else 0.0


def _generate(model: str, args: list[str], dest: Path) -> float:
    """Submit one job, wait, download the result to dest. Returns the credit cost."""
    credits = _cost(model, args)
    jobs = _hf(["generate", "create", model, *args, "--wait"])
    job = jobs[0] if isinstance(jobs, list) else jobs
    if job.get("status") != "completed" or not job.get("result_url"):
        fail(f"{model} job did not complete", why=json.dumps({k: job.get(k) for k in ("id", "status")}))
    urllib.request.urlretrieve(job["result_url"], dest)
    return credits


# ---------- images ----------


def _rgb(hex_colour: str) -> tuple[int, int, int]:
    if not HEX_RE.match(hex_colour):
        fail(f"background must be #RRGGBB, got {hex_colour!r}")
    return tuple(int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _flatten(still: Path, background: str, size: int = STILL) -> Image.Image:
    im = Image.open(still).convert("RGBA").resize((size, size), Image.LANCZOS)
    bg = Image.new("RGBA", im.size, (*_rgb(background), 255))
    bg.alpha_composite(im)
    return bg.convert("RGB")


def _circle(im: Image.Image, px: int) -> Image.Image:
    small = im.convert("RGB").resize((px, px), Image.LANCZOS)
    mask = Image.new("L", (px * 4, px * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, px * 4 - 1, px * 4 - 1), fill=255)
    out = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    out.paste(small, (0, 0), mask.resize((px, px), Image.LANCZOS))
    return out


def _sheet(images: list[tuple[str, Image.Image]], dest: Path, background: str) -> None:
    """One column per image: 384 px view, then a 48 px and a 96 px circle (the 1x and 2x of 48 pt)."""
    cell, pad = 384, 24
    w = len(images) * (cell + pad) + pad
    sheet = Image.new("RGB", (w, cell + 96 + pad * 3), _rgb(background))
    draw = ImageDraw.Draw(sheet)
    for i, (label, im) in enumerate(images):
        x = pad + i * (cell + pad)
        sheet.paste(im.convert("RGB").resize((cell, cell), Image.LANCZOS), (x, pad))
        c48, c96 = _circle(im, 48), _circle(im, 96)
        y = cell + pad * 2
        sheet.paste(c48, (x, y + 24), c48)
        sheet.paste(c96, (x + 72, y), c96)
        draw.text((x + 184, y + 40), label, fill=(40, 40, 40))
    sheet.save(dest)


def _alpha_box(path: Path) -> Optional[tuple[float, float, float]]:
    """Centre x, centre y and height of the opaque area, as fractions of the frame."""
    im = Image.open(path)
    if "A" not in im.getbands():
        return None
    box = im.getchannel("A").point(lambda v: 255 if v > 32 else 0).getbbox()
    if not box:
        return None
    s = im.size[0]
    return ((box[0] + box[2]) / 2 / s, (box[1] + box[3]) / 2 / s, (box[3] - box[1]) / s)


# ---------- video ----------


def _probe(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True,
    )
    return json.loads(out.stdout or "{}")


def _frames(path: Path, size: int) -> np.ndarray:
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"scale={size}:{size}:flags=lanczos", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        capture_output=True, check=True,
    ).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, size, size, 3)


def _encode(frames: np.ndarray, fps: float, dest: Path) -> int:
    """H.264, no audio, smallest CRF that keeps the file under the size cap."""
    for crf in (20, 23, 26, 29, 32):
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{LOOP}x{LOOP}", "-r", f"{fps}", "-i", "-",
             "-an", "-c:v", "libx264", "-preset", "slow", "-crf", str(crf), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dest)],
            input=frames.tobytes(), check=True,
        )
        if dest.stat().st_size <= LOOP_MAX_BYTES:
            return crf
    fail("loop does not fit in 1 MB even at CRF 32", hint="ask for a shorter loop")


def _diff(a: np.ndarray, b: np.ndarray) -> float:
    return round(float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()), 2)


# ---------- manifest ----------


def _manifest(bundle: Path) -> dict:
    path = bundle / "manifest.json"
    if not path.exists():
        fail(f"no manifest.json in {bundle}", hint="run avatar states first")
    return json.loads(path.read_text())


def _save_manifest(bundle: Path, manifest: dict) -> None:
    (bundle / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")


def _check(bundle: Path) -> dict:
    issues: list[str] = []
    m = _manifest(bundle)
    if m.get("v") != 1:
        issues.append("manifest v must be 1")
    if not m.get("name"):
        issues.append("manifest needs a name")
    if not HEX_RE.match(str(m.get("background", ""))):
        issues.append("background must be #RRGGBB")
    states = m.get("states") or {}
    if not states.get("idle", {}).get("still"):
        issues.append("states.idle.still is required")
    unknown = set(states) - set(STATES)
    if unknown:
        issues.append(f"unknown states: {sorted(unknown)}")

    report: dict[str, dict] = {}
    idle_box = None
    for state in STATES:
        entry = states.get(state)
        if not entry:
            continue
        r: dict[str, Any] = {}
        still = entry.get("still")
        if still:
            p = bundle / still
            if not NAME_RE.match(still) or not still.endswith(".png"):
                issues.append(f"{state}: still name {still!r} must match [a-z0-9-]+.png")
            elif not p.exists():
                issues.append(f"{state}: {still} is missing")
            else:
                im = Image.open(p)
                if im.size != (STILL, STILL):
                    issues.append(f"{state}: still is {im.size}, want {STILL}x{STILL}")
                box = _alpha_box(p)
                if box is None:
                    issues.append(f"{state}: still has no transparent background")
                else:
                    if box[2] > 0.9:
                        issues.append(f"{state}: character is {box[2]:.0%} of the frame height, keep it inside the centre circle")
                    if state == "idle":
                        idle_box = box
                    elif idle_box:
                        shift = max(abs(box[0] - idle_box[0]), abs(box[1] - idle_box[1]), abs(box[2] - idle_box[2]))
                        r["shift_vs_idle"] = round(shift, 3)
                        if shift > 0.08:
                            issues.append(f"{state}: character moved or resized {shift:.0%} against idle")
        loop = entry.get("loop")
        if loop:
            p = bundle / loop
            if not NAME_RE.match(loop) or not loop.endswith(".mp4"):
                issues.append(f"{state}: loop name {loop!r} must match [a-z0-9-]+.mp4")
            elif not p.exists():
                issues.append(f"{state}: {loop} is missing")
            else:
                info = _probe(p)
                streams = info.get("streams", [])
                video = [s for s in streams if s.get("codec_type") == "video"]
                if any(s.get("codec_type") == "audio" for s in streams):
                    issues.append(f"{state}: loop has an audio track")
                if not video or video[0].get("codec_name") != "h264" or (video[0].get("width"), video[0].get("height")) != (LOOP, LOOP):
                    issues.append(f"{state}: loop must be {LOOP}x{LOOP} H.264")
                dur = float(info.get("format", {}).get("duration", 0))
                size = p.stat().st_size
                r.update(duration=round(dur, 2), bytes=size)
                if not 2 <= dur <= 4.05:
                    issues.append(f"{state}: loop is {dur:.2f}s, want 2 to 4")
                if size > LOOP_MAX_BYTES:
                    issues.append(f"{state}: loop is {size} bytes, cap {LOOP_MAX_BYTES}")
                if video and still and (bundle / still).exists():
                    f = _frames(p, LOOP)
                    flat = np.asarray(_flatten(bundle / still, m.get("background", "#FFFFFF"), LOOP))
                    r["still_vs_first"] = _diff(flat, f[0])
                    r["seam"] = _diff(f[-1], f[0])
                    if r["still_vs_first"] > 4:
                        issues.append(f"{state}: first frame differs from the still ({r['still_vs_first']}/255)")
                    if r["seam"] > 6:
                        issues.append(f"{state}: loop seam jumps ({r['seam']}/255)")
        report[state] = r

    total = sum(f.stat().st_size for f in bundle.iterdir() if f.is_file())
    if total > BUNDLE_MAX_BYTES:
        issues.append(f"bundle is {total} bytes, cap {BUNDLE_MAX_BYTES}")
    for f in bundle.iterdir():
        if f.is_file() and f.name not in ("manifest.json", "preview.png") and not NAME_RE.match(f.name):
            issues.append(f"stray file {f.name}")
    return {"ok": not issues, "issues": issues, "states": report, "bytes": total}


# ---------- commands ----------


@app.callback()
def _root() -> None:
    """Character avatar toolbox."""


@app.command()
def candidates(
    brief: str = typer.Option(..., help="Who the character is, in one sentence."),
    style: str = typer.Option(..., help="One art-style sentence shared by every candidate and later state."),
    out: Path = typer.Option(..., help="Folder for c1.png..cN.png and sheet.png."),
    count: int = typer.Option(4, min=1, max=8),
    ref: Optional[Path] = typer.Option(None, help="Reference image of the character, if the owner gave one."),
    background: str = typer.Option("#F4F1EA", help="Preview colour behind the circles."),
    model: str = typer.Option(IMAGE_MODEL),
) -> None:
    """Generate N candidate stills of one character in one style, plus a sheet with 48 pt circle previews."""
    out.mkdir(parents=True, exist_ok=True)
    prompt = f"{style} Character: {brief} {FRAMING}"
    args = ["--prompt", prompt, "--aspect_ratio", "1:1"]
    if ref:
        args += ["--image", str(ref)]
    credits, files = 0.0, []
    for i in range(1, count + 1):
        dest = out / f"c{i}.png"
        credits += _generate(model, args, dest)
        files.append(str(dest))
    _sheet([(f"c{i + 1}", Image.open(f)) for i, f in enumerate(files)], out / "sheet.png", background)
    emit({"candidates": files, "sheet": str(out / "sheet.png"), "prompt": prompt}, {"credits": credits, "model": model})


@app.command()
def states(
    still: Path = typer.Option(..., help="The picked candidate."),
    bundle: Path = typer.Option(..., help="Bundle folder to create or update."),
    name: str = typer.Option(..., help="Character name for the manifest."),
    style: str = typer.Option(..., help="The style sentence used for the candidates."),
    background: str = typer.Option("#F4F1EA", help="#RRGGBB the app fills behind the transparent still."),
    only: str = typer.Option(",".join(STATES), help="Comma list of states to make."),
    pose: list[str] = typer.Option([], help="Override a state pose: state=description. Repeatable."),
    model: str = typer.Option(IMAGE_MODEL),
) -> None:
    """Derive the state stills from the picked still, cut the background out, and write the manifest."""
    _rgb(background)
    wanted = [s.strip() for s in only.split(",") if s.strip()]
    bad = [s for s in wanted if s not in STATES]
    if bad:
        fail(f"unknown states {bad}", hint=f"use {STATES}")
    poses = dict(STATE_POSE)
    for item in pose:
        key, _, desc = item.partition("=")
        poses[key.strip()] = desc.strip()
    bundle.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((bundle / "manifest.json").read_text()) if (bundle / "manifest.json").exists() else {"v": 1, "states": {}}
    manifest.update(v=1, name=name, style=style, background=background)
    credits = 0.0
    with tempfile.TemporaryDirectory() as tmp:
        for state in wanted:
            src = Path(tmp) / f"{state}-src.png"
            if state == "idle":
                src.write_bytes(still.read_bytes())
            else:
                prompt = (
                    f"Same character, same art style, same colours, same framing, same size and position, same plain background. "
                    f"Change only the expression and pose: {poses[state]}. Keep everything else identical. {style}"
                )
                credits += _generate(model, ["--image", str(still), "--prompt", prompt, "--aspect_ratio", "1:1"], src)
            cut = Path(tmp) / f"{state}-cut.png"
            credits += _generate(CUTOUT_MODEL, ["--image", str(src)], cut)
            Image.open(cut).convert("RGBA").resize((STILL, STILL), Image.LANCZOS).save(bundle / f"{state}.png")
            manifest["states"].setdefault(state, {})["still"] = f"{state}.png"
            manifest["states"][state].pop("loop", None)  # a new still invalidates its old loop
    _save_manifest(bundle, manifest)
    order = [s for s in STATES if s in manifest["states"]]
    _sheet([(s, _flatten(bundle / manifest["states"][s]["still"], background)) for s in order], bundle / "preview.png", background)
    report = _check(bundle)
    emit({"bundle": str(bundle), "preview": str(bundle / "preview.png"), "check": report}, {"credits": credits})


@app.command()
def loop(
    bundle: Path = typer.Option(...),
    state: str = typer.Option(..., help="One of idle, working, waiting, sleeping."),
    motion: Optional[str] = typer.Option(None, help="What moves, overriding the default for the state."),
    seconds: int = typer.Option(4, min=3, max=4, help="Generated length; the loop keeps all of it."),
    model: str = typer.Option(LOOP_MODEL),
) -> None:
    """Animate one state's still into a loop that ends where it starts (first frame = last frame = still) and add it to the manifest."""
    m = _manifest(bundle)
    entry = m.get("states", {}).get(state)
    if not entry or not entry.get("still"):
        fail(f"state {state!r} has no still", hint="run avatar states first")
    background = m["background"]
    what = motion or STATE_MOTION.get(state, "moves a little")
    prompt = (
        f"The character {what}. Small, gentle motion only. Static camera, no zoom, no pan. "
        f"The background stays one flat even colour. No new objects, same art style."
    )
    with tempfile.TemporaryDirectory() as tmp:
        flat = Path(tmp) / "flat.png"
        _flatten(bundle / entry["still"], background).save(flat)
        raw = Path(tmp) / "raw.mp4"
        args = ["--prompt", prompt, "--start-image", str(flat), "--end-image", str(flat), "--aspect_ratio", "1:1", "--duration", str(seconds), "--sound", "off"]
        credits = _generate(model, args, raw)
        stream = next(s for s in _probe(raw)["streams"] if s.get("codec_type") == "video")
        num, den = stream.get("r_frame_rate", "24/1").split("/")
        fps = float(num) / float(den)
        frames = _frames(raw, LOOP).copy()
    still = np.asarray(_flatten(bundle / entry["still"], background, LOOP))
    # Pin the seam: frame 0 is the still, the last frames ease back into it, and the
    # final frame (a copy of the start in a first = last generation) is dropped so the
    # loop does not stall on it.
    frames = frames[:-1]
    frames[0] = still
    ease = min(6, len(frames) // 4)
    for k in range(ease):
        t = (k + 1) / (ease + 1)
        i = len(frames) - ease + k
        frames[i] = (frames[i] * (1 - t) + still * t).astype(np.uint8)
    dest = bundle / f"{state}.mp4"
    crf = _encode(frames, fps, dest)
    entry["loop"] = dest.name
    _save_manifest(bundle, m)
    report = _check(bundle)
    emit({"loop": str(dest), "crf": crf, "check": report["states"].get(state), "issues": report["issues"]}, {"credits": credits, "model": model})


@app.command()
def check(bundle: Path = typer.Option(...)) -> None:
    """Validate a bundle against the format: sizes, transparency, character drift, loop seam, file names, total size."""
    emit(_check(bundle))


@app.command()
def publish(
    bundle: Path = typer.Option(...),
    target: str = typer.Option(..., help="Unix socket of the app that installs bundles, e.g. /run/kilo/kilo.sock."),
) -> None:
    """Validate, then hand the bundle folder to an app over its socket: {"avatar_set": "<abs path>"}."""
    report = _check(bundle)
    if not report["ok"]:
        fail("bundle does not pass check", why="; ".join(report["issues"]), hint="fix it with avatar states / loop")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(30)
    try:
        sock.connect(target)
        sock.sendall((json.dumps({"avatar_set": str(bundle.resolve())}) + "\n").encode())
        reply = b""
        while not reply.endswith(b"\n"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            reply += chunk
    except OSError as e:
        fail(f"cannot reach {target}", why=str(e), hint="is the app running on this host?")
    finally:
        sock.close()
    try:
        answer = json.loads(reply.decode().strip().splitlines()[0])
    except (json.JSONDecodeError, IndexError):
        fail("app sent an unreadable reply", why=reply[:300].decode(errors="replace"))
    if not answer.get("ok"):
        fail("app refused the bundle", why=str(answer.get("error")))
    emit({"installed": answer.get("id"), "target": target})


if __name__ == "__main__":
    app()
