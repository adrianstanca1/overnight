"""Media AI helpers for Viralio.

Real providers are used only when configured/available. Every fallback is explicit
and reported by the caller. No secrets are hardcoded.
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_VAULT_DIR = Path(
    "/var/lib/openbot/.config/OpenBot/agent-api-keys/.vault/"
    "agent-80dc0c79-26cf-463c-ae1d-cef4a8ebdc49"
)
NVIDIA_CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
NVIDIA_VLM_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
NVIDIA_CHAT_MODEL = "nvidia/nemotron-3.5-bolt-e4b"
LTX_SPACE = "Lightricks/ltx-video-distilled"


def _read_vault_secret(name: str) -> str | None:
    """Read a secret from env first, then from the configured vault dir."""
    value = os.environ.get(name)
    if value and value.strip():
        return value.strip()
    vault_dir = Path(os.environ.get("VIRALIO_VAULT_DIR", str(DEFAULT_VAULT_DIR)))
    path = vault_dir / name
    try:
        content = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return content or None


def _ffmpeg(args: list[str], timeout: int = 300) -> None:
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "ffmpeg failed")[-1200:])
    out = Path(args[-1])
    if not out.exists() or out.stat().st_size == 0:
        raise RuntimeError("ffmpeg produced no output")


def _ffprobe_size(path: Path) -> tuple[int | None, int | None]:
    try:
        result = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height",
                "-of",
                "csv=p=0",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        line = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
        width, height = line.split(",")[:2]
        return int(width), int(height)
    except Exception:
        return None, None


def _even(value: int) -> int:
    value = int(value)
    return value - (value % 2)


def _normalize_video(
    source: Path,
    output_path: Path,
    width: int,
    height: int,
    duration: int,
) -> None:
    """Scale/pad to requested size and loop+trim to requested duration."""
    width = max(2, _even(width))
    height = max(2, _even(height))
    duration = max(1, int(duration))
    # -stream_loop -1 loops input; -t trims. Scale+pad preserves aspect.
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=25"
    )
    _ffmpeg(
        [
            "-stream_loop",
            "-1",
            "-i",
            str(source),
            "-t",
            str(duration),
            "-vf",
            vf,
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        timeout=600,
    )


def _local_zoompan_fallback(
    image_path: Path | None,
    prompt: str,
    output_path: Path,
    width: int,
    height: int,
    duration: int,
) -> None:
    width = max(2, _even(width))
    height = max(2, _even(height))
    duration = max(1, int(duration))
    frames = max(25, duration * 25)
    if image_path and Path(image_path).exists():
        inp = ["-loop", "1", "-i", str(image_path)]
        base = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
        )
    else:
        # Text-only fallback: generate a simple colored background with prompt text-free motion.
        # Keep it honest: visual motion only, no fake AI content.
        inp = ["-f", "lavfi", "-i", f"color=c=#1a1033:s={width}x{height}:r=25"]
        base = ""
    vf = (
        base
        + f"zoompan=z='min(zoom+0.0015,1.12)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        + f"d={frames}:s={width}x{height}:fps=25,format=yuv420p"
    )
    _ffmpeg(
        [
            *inp,
            "-vf",
            vf,
            "-t",
            str(duration),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output_path),
        ],
        timeout=300,
    )


def _download_to(url: str, dest: Path, timeout: int = 180) -> None:
    req = Request(url, headers={"User-Agent": "ViralioMediaAI/1.0"})
    with urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    if not data:
        raise RuntimeError("downloaded empty video")
    dest.write_bytes(data)


def _hf_ltx_generate(prompt: str, image_path: Path | None, tmp: Path) -> Path:
    """Generate a video via HuggingFace LTX-Video Space. Returns downloaded MP4 path."""
    try:
        from gradio_client import Client, handle_file  # type: ignore
    except Exception as exc:
        raise RuntimeError(f"gradio_client unavailable: {exc}") from exc

    token = _read_vault_secret("HF_TOKEN")
    # gradio_client versions differ on token arg name; try both.
    client = None
    errors = []
    for kwargs in ({"token": token}, {"hf_token": token}, {}):
        try:
            client = Client(LTX_SPACE, **kwargs)
            break
        except TypeError as exc:
            errors.append(str(exc))
            continue
        except Exception as exc:
            errors.append(str(exc))
            continue
    if client is None:
        raise RuntimeError("could not connect to HF LTX Space: " + " | ".join(errors)[-400:])

    out = None
    if image_path and Path(image_path).exists():
        # Try common image-to-video endpoint names/arg shapes.
        last_err = None
        for call in (
            lambda: client.predict(input_image_filepath=handle_file(str(image_path)), prompt=prompt, negative_prompt="", seed=0, height=512, width=768, num_frames=97, frame_rate=25, num_inference_steps=30, api_name="/image_to_video"),
            lambda: client.predict(handle_file(str(image_path)), prompt, "", 0, 512, 768, 97, 25, 30, api_name="/image_to_video"),
            lambda: client.predict(image=handle_file(str(image_path)), prompt=prompt, api_name="/image_to_video"),
            lambda: client.predict(handle_file(str(image_path)), prompt, api_name="/image_to_video"),
        ):
            try:
                out = call()
                break
            except Exception as exc:
                last_err = exc
        if out is None:
            raise RuntimeError(f"HF LTX image_to_video failed: {last_err}")
    else:
        last_err = None
        for call in (
            lambda: client.predict(prompt=prompt, negative_prompt="", height=512, width=768, num_frames=97, frame_rate=25, num_inference_steps=30, seed=0, api_name="/text_to_video"),
            lambda: client.predict(prompt, "", 512, 768, 97, 25, 30, 0, api_name="/text_to_video"),
            lambda: client.predict(prompt, api_name="/text_to_video"),
        ):
            try:
                out = call()
                break
            except Exception as exc:
                last_err = exc
        if out is None:
            raise RuntimeError(f"HF LTX text_to_video failed: {last_err}")

    # Result may be a dict with 'video'/'path'/'url', a filepath string, or a tuple.
    candidate = out
    if isinstance(out, (list, tuple)):
        # pick first path-like/video-like value
        candidate = None
        for item in out:
            if isinstance(item, (str, dict)):
                candidate = item
                break
        if candidate is None and out:
            candidate = out[0]
    path = None
    url = None
    if isinstance(candidate, dict):
        for k in ("video", "path", "name", "url"):
            v = candidate.get(k)
            if isinstance(v, str) and v:
                if v.startswith("http://") or v.startswith("https://"):
                    url = v
                else:
                    path = v
                break
        if path is None and url is None:
            # sometimes nested
            for v in candidate.values():
                if isinstance(v, str) and (v.startswith("http") or v.endswith(".mp4")):
                    if v.startswith("http"):
                        url = v
                    else:
                        path = v
                    break
    elif isinstance(candidate, str):
        if candidate.startswith("http://") or candidate.startswith("https://"):
            url = candidate
        else:
            path = candidate
    if path:
        src = Path(path)
        if not src.exists():
            raise RuntimeError("HF LTX returned a path that does not exist")
        dest = tmp / "hf-ltx.mp4"
        shutil.copyfile(src, dest)
        return dest
    if url:
        dest = tmp / "hf-ltx.mp4"
        _download_to(url, dest)
        return dest
    raise RuntimeError(f"HF LTX returned unsupported result type: {type(out).__name__}")


def generate_ai_video(
    prompt: str,
    image_path: str | Path | None,
    output_path: str | Path,
    duration: int,
    fmt: str,
    job_id: str,
    fal_fn=None,
) -> tuple[str, bool, str | None]:
    """Generate a real AI video when possible, otherwise explicit local fallback.

    Returns (engine, fallback, note).
    """
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img = Path(image_path) if image_path else None
    if img and not img.exists():
        img = None
    duration = max(2, min(15, int(duration or 5)))
    # Determine target size from fmt.
    fmt_l = (fmt or "").lower()
    if "9:16" in fmt_l or "vertical" in fmt_l:
        width, height = 720, 1280
    elif "1:1" in fmt_l or "square" in fmt_l:
        width, height = 1024, 1024
    else:
        width, height = 1280, 720

    notes: list[str] = []

    # (a) fal.ai path when key present and callable provided.
    fal_key = _read_vault_secret("FAL_API_KEY")
    if fal_key and fal_fn is not None:
        try:
            # fal_fn is expected to produce a video file at output_path (or return a path).
            result = fal_fn(prompt=prompt, image_path=str(img) if img else None, output_path=str(output_path), duration=duration, fmt=fmt, job_id=job_id)
            # Accept either None (wrote output_path) or a path.
            if isinstance(result, (str, Path)):
                candidate = Path(result)
                if candidate != output_path and candidate.exists():
                    _normalize_video(candidate, output_path, width, height, duration)
                elif candidate.exists():
                    # normalize in place via temp
                    with tempfile.TemporaryDirectory(dir=str(output_path.parent)) as td:
                        tmp_norm = Path(td) / "norm.mp4"
                        _normalize_video(candidate, tmp_norm, width, height, duration)
                        shutil.copyfile(tmp_norm, output_path)
            if not output_path.exists() or output_path.stat().st_size == 0:
                raise RuntimeError("fal function completed but produced no output")
            # Ensure requested format/duration.
            with tempfile.TemporaryDirectory(dir=str(output_path.parent)) as td:
                tmp_norm = Path(td) / "norm.mp4"
                _normalize_video(output_path, tmp_norm, width, height, duration)
                shutil.copyfile(tmp_norm, output_path)
            return "fal", False, None
        except Exception as exc:
            notes.append(f"fal failed: {exc}")

    # (b) HuggingFace LTX-Video Space.
    try:
        with tempfile.TemporaryDirectory(dir=str(output_path.parent)) as td:
            tmp = Path(td)
            hf_video = _hf_ltx_generate(prompt or "cinematic motion", img, tmp)
            _normalize_video(hf_video, output_path, width, height, duration)
        return "hf-ltx", False, None
    except Exception as exc:
        notes.append(f"HF LTX unavailable: {exc}")

    # (c) Local ffmpeg fallback (honest).
    try:
        _local_zoompan_fallback(img, prompt or "", output_path, width, height, duration)
    except Exception as exc:
        raise RuntimeError("Local video fallback failed: " + str(exc)) from exc
    reason = "; ".join(notes)[-500:] if notes else "No AI video provider configured."
    note = f"Local motion fallback used (no real AI video). Reason: {reason}"
    return "local-fallback", True, note


def _extract_frames(video_path: Path, out_dir: Path, count: int = 5) -> list[Path]:
    """Extract evenly spaced frames using ffmpeg."""
    # Get duration
    duration = None
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video_path)],
            capture_output=True, text=True, timeout=15,
        )
        duration = float(result.stdout.strip().splitlines()[0])
    except Exception:
        duration = None
    frames: list[Path] = []
    count = max(3, min(5, int(count)))
    if duration and duration > 0:
        # pick timestamps avoiding very start/end
        for i in range(count):
            t = duration * (i + 1) / (count + 1)
            out = out_dir / f"frame_{i}.jpg"
            try:
                _ffmpeg(["-ss", f"{t:.3f}", "-i", str(video_path), "-frames:v", "1", "-q:v", "2", str(out)], timeout=60)
                if out.exists() and out.stat().st_size > 0:
                    frames.append(out)
            except Exception:
                continue
    if not frames:
        # fallback: sample by frame number
        for i in range(count):
            out = out_dir / f"frame_{i}.jpg"
            try:
                _ffmpeg(["-i", str(video_path), "-vf", f"select=eq(n\\,{i*10})", "-frames:v", "1", "-q:v", "2", str(out)], timeout=60)
                if out.exists() and out.stat().st_size > 0:
                    frames.append(out)
            except Exception:
                continue
    if not frames:
        # last resort first frame
        out = out_dir / "frame_0.jpg"
        _ffmpeg(["-i", str(video_path), "-frames:v", "1", "-q:v", "2", str(out)], timeout=60)
        if out.exists():
            frames.append(out)
    return frames


def _image_to_data_url(path: Path) -> str:
    data = path.read_bytes()
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    b64 = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{b64}"


def _nvidia_chat(messages: list[dict], model: str, max_tokens: int = 500, timeout: int = 90) -> str:
    key = _read_vault_secret("NVIDIA_NGC_API_KEY")
    if not key:
        raise RuntimeError("NVIDIA_NGC_API_KEY is not configured")
    payload = {"model": model, "messages": messages, "max_tokens": max_tokens, "temperature": 0.2}
    req = Request(
        NVIDIA_CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "ViralioMediaAI/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"NVIDIA API error {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"NVIDIA API connection failed: {exc}") from exc
    choices = body.get("choices") or []
    if not choices:
        raise RuntimeError("NVIDIA API returned no choices")
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        # multimodal responses may return parts
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text") or ""))
            elif isinstance(part, str):
                parts.append(part)
        content = "\n".join(parts)
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("NVIDIA API returned empty content")
    return content.strip()


def _parse_json_regions(text: str, width: int, height: int) -> list[dict[str, int]]:
    """Parse model JSON into safe in-frame regions."""
    # Extract JSON object if wrapped in prose.
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return []
    try:
        obj = json.loads(m.group(0))
    except Exception:
        return []
    raw = obj.get("regions") if isinstance(obj, dict) else None
    if not isinstance(raw, list):
        return []
    regions: list[dict[str, int]] = []
    for item in raw[:20]:
        if not isinstance(item, dict):
            continue
        try:
            x = int(round(float(item.get("x", 0))))
            y = int(round(float(item.get("y", 0))))
            w = int(round(float(item.get("width", 0))))
            h = int(round(float(item.get("height", 0))))
        except Exception:
            continue
        if w < 4 or h < 4:
            continue
        # clamp
        x = max(0, min(x, width - 2))
        y = max(0, min(y, height - 2))
        w = max(2, min(w, width - x))
        h = max(2, min(h, height - y))
        # even align and keep inside
        x = x - (x % 2)
        y = y - (y % 2)
        w = w - (w % 2)
        h = h - (h % 2)
        # leave 1px border for ffmpeg delogo
        if x < 1:
            x = 1
        if y < 1:
            y = 1
        if x + w >= width - 1:
            w = width - x - 2
        if y + h >= height - 1:
            h = height - y - 2
        w = max(2, w - (w % 2))
        h = max(2, h - (h % 2))
        if w >= 4 and h >= 4:
            regions.append({"x": x, "y": y, "width": w, "height": h})
    return regions


def _merge_regions(regions: list[dict[str, int]], width: int, height: int) -> list[dict[str, int]]:
    if not regions:
        return []
    # simple merge of overlapping/nearby boxes
    regs = [dict(r) for r in regions]
    merged: list[dict[str, int]] = []
    for r in sorted(regs, key=lambda a: (a["y"], a["x"])):
        r = dict(r)
        # pad a bit
        pad_x = max(4, int(r["width"] * 0.04))
        pad_y = max(4, int(r["height"] * 0.25))
        r["x"] = max(1, r["x"] - pad_x)
        r["y"] = max(1, r["y"] - pad_y)
        r["width"] = min(width - r["x"] - 2, r["width"] + pad_x * 2)
        r["height"] = min(height - r["y"] - 2, r["height"] + pad_y * 2)
        if not merged:
            merged.append(r)
            continue
        last = merged[-1]
        # merge if overlapping or close vertically/horizontally
        if (r["x"] <= last["x"] + last["width"] + 10 and r["x"] + r["width"] + 10 >= last["x"]
                and r["y"] <= last["y"] + last["height"] + 10 and r["y"] + r["height"] + 10 >= last["y"]):
            nx = min(last["x"], r["x"])
            ny = min(last["y"], r["y"])
            nw = max(last["x"] + last["width"], r["x"] + r["width"]) - nx
            nh = max(last["y"] + last["height"], r["y"] + r["height"]) - ny
            last.update({"x": nx, "y": ny, "width": nw, "height": nh})
        else:
            merged.append(r)
    # final clamp/even
    out = []
    for r in merged:
        x = max(1, _even(int(r["x"])))
        y = max(1, _even(int(r["y"])))
        w = _even(int(r["width"]))
        h = _even(int(r["height"]))
        if x + w >= width - 1:
            w = _even(width - x - 2)
        if y + h >= height - 1:
            h = _even(height - y - 2)
        if w >= 4 and h >= 4:
            out.append({"x": x, "y": y, "width": w, "height": h})
    return out


def _detect_regions_vlm(frames: list[Path], width: int, height: int) -> list[dict[str, int]]:
    key = _read_vault_secret("NVIDIA_NGC_API_KEY")
    if not key:
        raise RuntimeError("NVIDIA_NGC_API_KEY not configured")
    # Use up to 3 frames to limit payload.
    use_frames = frames[:3]
    content: list[dict[str, Any]] = [
        {
            "type": "text",
            "text": (
                "You detect burned-in subtitle/caption text in video frames. "
                "Return ONLY JSON with pixel bounding boxes in the original frame coordinates "
                f"(frame size {width}x{height}). Format: "
                '{"regions":[{"x":int,"y":int,"width":int,"height":int}]}. '
                "Include only regions that contain subtitle/caption text. "
                "If none, return {\"regions\":[]}. No markdown."
            ),
        }
    ]
    for p in use_frames:
        content.append({"type": "image_url", "image_url": {"url": _image_to_data_url(p)}})
    raw = _nvidia_chat([{"role": "user", "content": content}], NVIDIA_VLM_MODEL, max_tokens=400, timeout=120)
    regions = _parse_json_regions(raw, width, height)
    return _merge_regions(regions, width, height)


def _detect_regions_local_cv(frames: list[Path], width: int, height: int) -> list[dict[str, int]]:
    """Local CV: find subtitle-like horizontal text bands using gradient + contrast."""
    try:
        import numpy as np
        from PIL import Image
        from scipy import ndimage
    except Exception as exc:
        raise RuntimeError(f"local CV dependencies unavailable: {exc}") from exc

    if not frames:
        return []
    masks = []
    for p in frames:
        try:
            img = Image.open(p).convert("L").resize((width, height))
        except Exception:
            continue
        arr = np.asarray(img, dtype=np.float32) / 255.0
        # horizontal gradient energy (text edges)
        gx = ndimage.sobel(arr, axis=1, mode="reflect")
        gy = ndimage.sobel(arr, axis=0, mode="reflect")
        grad = np.hypot(gx, gy)
        # normalize
        gmax = float(grad.max()) or 1.0
        grad_n = grad / gmax
        # bright/dark extremes often indicate subtitles (white text / dark outline)
        lum = arr
        bright = lum > 0.78
        dark = lum < 0.22
        # combine: strong edges and high-contrast pixels
        edge_mask = grad_n > 0.28
        contrast_mask = (bright | dark) & (grad_n > 0.12)
        mask = (edge_mask | contrast_mask).astype(np.float32)
        masks.append(mask)
    if not masks:
        return []

    mean_mask = np.mean(np.stack(masks, axis=0), axis=0)
    # Focus on lower 35% and top 15% (common caption locations)
    band_scores = []
    row_energy = mean_mask.mean(axis=1)
    # smooth rows
    row_energy = ndimage.uniform_filter1d(row_energy, size=max(3, height // 40))
    overall = float(row_energy.mean()) + 1e-6
    threshold = max(overall * 1.8, float(np.percentile(row_energy, 85)))

    def scan_band(y0: int, y1: int) -> list[tuple[int, int, float]]:
        segments = []
        in_seg = False
        start = y0
        score_acc = 0.0
        count = 0
        for y in range(y0, y1):
            val = float(row_energy[y])
            active = val >= threshold
            if active and not in_seg:
                in_seg = True
                start = y
                score_acc = val
                count = 1
            elif active and in_seg:
                score_acc += val
                count += 1
            elif not active and in_seg:
                in_seg = False
                end = y
                if end - start >= max(6, height // 80):
                    segments.append((start, end, score_acc / max(1, count)))
            # gap tolerance: handled by smoothing
        if in_seg:
            end = y1
            if end - start >= max(6, height // 80):
                segments.append((start, end, score_acc / max(1, count)))
        return segments

    lower_y0 = int(height * 0.65)
    upper_y1 = int(height * 0.15)
    candidates = []
    for seg_start, seg_end, score in scan_band(lower_y0, height):
        candidates.append((seg_start, seg_end, score, "lower"))
    for seg_start, seg_end, score in scan_band(0, max(upper_y1, 1)):
        candidates.append((seg_start, seg_end, score, "upper"))

    if not candidates:
        return []

    regions: list[dict[str, int]] = []
    for seg_start, seg_end, score, where in candidates:
        # determine horizontal extent where mask is active
        band = mean_mask[seg_start:seg_end, :]
        col_energy = band.mean(axis=0)
        col_energy = ndimage.uniform_filter1d(col_energy, size=max(3, width // 40))
        cthr = max(float(col_energy.mean()) * 1.5, float(np.percentile(col_energy, 75)))
        active_cols = np.where(col_energy >= cthr)[0]
        if active_cols.size == 0:
            # fallback to wide centered box
            x0, x1 = int(width * 0.1), int(width * 0.9)
        else:
            x0 = int(active_cols[0])
            x1 = int(active_cols[-1]) + 1
        # pad
        pad_x = max(8, int(width * 0.03))
        pad_y = max(6, int((seg_end - seg_start) * 0.25))
        x = max(1, x0 - pad_x)
        y = max(1, seg_start - pad_y)
        w = min(width - x - 2, (x1 - x0) + pad_x * 2)
        h = min(height - y - 2, (seg_end - seg_start) + pad_y * 2)
        # sanity: subtitles are usually wide, not tiny
        if w < width * 0.15 or h < 8:
            continue
        # avoid giant region covering most frame
        if h > height * 0.45:
            continue
        regions.append({"x": _even(x), "y": _even(y), "width": _even(w), "height": _even(h)})

    return _merge_regions(regions, width, height)


def detect_subtitle_regions(video_path: str | Path, width: int, height: int) -> tuple[list[dict], str]:
    """Detect burned-in subtitle regions. Returns (regions, mode)."""
    video_path = Path(video_path)
    width = int(width)
    height = int(height)
    if width <= 0 or height <= 0:
        size = _ffprobe_size(video_path)
        width = width or (size[0] or 1280)
        height = height or (size[1] or 720)

    frames: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="viralio-sub-") as td:
        tmp = Path(td)
        try:
            frames = _extract_frames(video_path, tmp, count=5)
        except Exception:
            frames = []

        # (a) VLM when key present
        if _read_vault_secret("NVIDIA_NGC_API_KEY") and frames:
            try:
                regions = _detect_regions_vlm(frames, width, height)
                if regions:
                    return regions, "auto-vlm"
            except Exception:
                pass

        # (b) local CV
        if frames:
            try:
                regions = _detect_regions_local_cv(frames, width, height)
                if regions:
                    return regions, "auto-local-cv"
            except Exception:
                pass

    # (c) fixed bottom band fallback
    band = max(24, int(round(height * 0.20)))
    band = min(band - (band % 2), max(2, height - 4))
    y = max(1, height - band - 2)
    x = 2
    w = max(2, _even(width - 4))
    h = max(2, _even(min(band, height - y - 2)))
    return [{"x": x, "y": y, "width": w, "height": h}], "default-bottom-band"


def prompt_from_photo(image_path: str | Path) -> tuple[str, str]:
    """Generate a vivid prompt from an image using NVIDIA VLM. No fake prompts."""
    key = _read_vault_secret("NVIDIA_NGC_API_KEY")
    if not key:
        raise PermissionError("NVIDIA_NGC_API_KEY is not configured; prompt-from-photo is unavailable.")
    image_path = Path(image_path)
    if not image_path.exists():
        raise FileNotFoundError("image not found")
    data_url = _image_to_data_url(image_path)
    content = [
        {
            "type": "text",
            "text": (
                "Look at this image and write one concise, vivid prompt for generating a short video or image inspired by it. "
                "Describe subject, setting, lighting, mood, camera/style. Return only the prompt text, no quotes, no markdown."
            ),
        },
        {"type": "image_url", "image_url": {"url": data_url}},
    ]
    prompt = _nvidia_chat([{"role": "user", "content": content}], NVIDIA_VLM_MODEL, max_tokens=220, timeout=90)
    prompt = " ".join(prompt.split()).strip().strip('"')
    if not prompt:
        raise RuntimeError("VLM returned an empty prompt")
    return prompt[:500], "nvidia-vlm"


def chat_reply(message: str, history: list[dict] | None = None) -> tuple[str, str]:
    """Multi-turn chat reply. Returns (reply, provider)."""
    message = str(message or "").strip()
    if not message:
        raise ValueError("message is required")

    # normalize history
    msgs: list[dict[str, str]] = []
    if isinstance(history, list):
        for item in history[-10:]:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
            if role not in {"user", "assistant"} or not content:
                continue
            msgs.append({"role": role, "content": content[:2000]})
    msgs.append({"role": "user", "content": message[:2000]})

    system = {
        "role": "system",
        "content": "You are Viralio, a concise creative assistant for a video/image creation app. Reply naturally in the user's language. Be practical and specific. Do not mention internal models unless asked.",
    }

    # (a) NVIDIA chat when key present
    if _read_vault_secret("NVIDIA_NGC_API_KEY"):
        try:
            reply = _nvidia_chat([system, *msgs], NVIDIA_CHAT_MODEL, max_tokens=500, timeout=60)
            return reply[:4000], "nvidia"
        except Exception:
            pass

    # (b) Pollinations fallback (no key). Use a compact text prompt including history.
    lines = []
    for m in msgs[-10:]:
        prefix = "User" if m["role"] == "user" else "Assistant"
        lines.append(f"{prefix}: {m['content']}")
    prompt = (
        "You are Viralio, a concise creative assistant. Reply naturally in the user's language. "
        "Do not mention that you are an AI language model unless asked.\n\n"
        + "\n".join(lines)
        + "\nAssistant:"
    )
    url = "https://text.pollinations.ai/" + __import__("urllib.parse").parse.quote(prompt, safe="")
    req = Request(url, headers={"User-Agent": "ViralioMediaAI/1.0"})
    try:
        with urlopen(req, timeout=45) as resp:
            text = resp.read().decode("utf-8", errors="replace").strip()
    except Exception as exc:
        raise RuntimeError(f"chat provider failed: {exc}") from exc
    if not text:
        raise RuntimeError("chat provider returned an empty reply")
    return text[:4000], "pollinations"
