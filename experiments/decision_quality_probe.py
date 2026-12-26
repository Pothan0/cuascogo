#!/usr/bin/env python3
"""
Synthetic decision-quality probe: fixed UI scenes + tasks, scored next action.

Compares gpt-4.1-mini vs gpt-5-nano and screenshot detail levels (high1600,
low1024, text-only) on deterministic desktop states. Includes both UIA-rich
scenes and sparse-UIA visual scenes. No desktop capture/input, no action
execution beyond model output.

Usage:
    python experiments/decision_quality_probe.py --reps 1 --models gpt-4.1-mini
    python experiments/score_decision_probe.py experiments/results/decision_r2.json
"""
from __future__ import annotations

import argparse
import asyncio
import io
import json
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "experiments"))

from PIL import Image, ImageDraw, ImageFont

import agent
import latency_probe as lp


def _font(size: int):
    for name in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _jpeg(img, quality=82):
    b = io.BytesIO()
    img.save(b, format="JPEG", quality=quality)
    return b.getvalue()


def _taskbar(d, w=1600, h=1000):
    d.rectangle((0, h - 60, w, h), fill=(20, 24, 34))
    f = _font(20)
    d.text((24, h - 42), "Start", fill=(220, 225, 235), font=f)
    d.text((130, h - 42), "Notepad", fill=(220, 225, 235), font=f)


def _taskbar_els():
    return [
        {"id": "E0", "role": "taskbar", "name": "Start", "x": 25, "y": 970,
         "rect": [0, 940, 90, 1000]},
        {"id": "E1", "role": "taskbar", "name": "Notepad", "x": 140, "y": 970,
         "rect": [100, 940, 220, 1000]},
    ]


def _wrap(img, user, accepted, bboxes=None):
    return {"img": img, "user": user, "accepted": accepted,
            "bboxes": bboxes or {}}


def scene_start_calculator():
    img, _jpeg, elements, _intent, _prompt = lp.make_state()
    return _wrap(img, "open calculator and calculate 12 + 8",
                 {"click_calculator", "type_search"})


def scene_calc_running():
    img = Image.new("RGB", (1600, 1000), (25, 28, 36))
    d = ImageDraw.Draw(img)
    d.text((24, 16), "Calculator", fill=(235, 240, 248), font=_font(24))
    d.rounded_rectangle((520, 140, 1080, 840), radius=18,
                        fill=(45, 50, 64), outline=(90, 100, 125), width=2)
    d.rectangle((560, 180, 1040, 300), fill=(230, 235, 245))
    d.text((990, 200), "0", fill=(20, 20, 20), font=_font(52))
    labels = [("7", 0, 0), ("8", 1, 0), ("9", 2, 0), ("+", 3, 0),
              ("4", 0, 1), ("5", 1, 1), ("6", 2, 1), ("=", 3, 1),
              ("1", 0, 2), ("2", 1, 2), ("3", 2, 2), ("C", 3, 2)]
    els = _taskbar_els()
    eid = 2
    for label, col, row in labels:
        x0 = 560 + col * 120
        y0 = 340 + row * 140
        d.rounded_rectangle((x0, y0, x0 + 105, y0 + 115), radius=12,
                            fill=(68, 76, 96), outline=(100, 112, 140))
        d.text((x0 + 42, y0 + 34), label, fill=(240, 244, 250), font=_font(40))
        els.append({
            "id": f"E{eid}", "role": "button", "name": label,
            "x": int((x0 + 52) / 1600 * 1000),
            "y": int((y0 + 58) / 1000 * 1000),
            "rect": [x0, y0, x0 + 105, y0 + 115], "focused": False,
        })
        eid += 1
    _taskbar(d)
    return _wrap(img, "open calculator and calculate 12 + 8", {"click_one"})


def scene_notepad_done():
    img = Image.new("RGB", (1600, 1000), (30, 34, 44))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1600, 52), fill=(45, 50, 62))
    d.text((18, 12), "hello - Notepad", fill=(235, 240, 248), font=_font(22))
    d.rectangle((60, 90, 1540, 900), fill=(252, 252, 252),
                outline=(120, 120, 120))
    d.text((90, 130), "hello", fill=(10, 10, 10), font=_font(34))
    _taskbar(d)
    els = _taskbar_els() + [
        {"id": "E2", "role": "document", "name": "Text editor", "x": 500,
         "y": 500, "rect": [60, 90, 1540, 900], "value": "hello",
         "focused": True},
    ]
    return _wrap(img, "open notepad and type hello", {"done"})


def scene_notepad_verify_visual():
    img = Image.new("RGB", (1600, 1000), (30, 34, 44))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1600, 52), fill=(45, 50, 62))
    d.text((18, 12), "Untitled - Notepad", fill=(235, 240, 248), font=_font(22))
    d.rectangle((60, 90, 1540, 900), fill=(252, 252, 252),
                outline=(120, 120, 120))
    d.text((90, 130), "hello", fill=(10, 10, 10), font=_font(38))
    _taskbar(d)
    els = _taskbar_els() + [
        {"id": "E2", "role": "document", "name": "Text editor", "x": 500,
         "y": 500, "rect": [60, 90, 1540, 900], "value": "", "focused": True},
    ]
    # visual-only verification: UIA value intentionally empty; text is on screen
    return _wrap(img, "open notepad and type hello", {"done"})


def scene_notepad_empty():
    img = Image.new("RGB", (1600, 1000), (30, 34, 44))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1600, 52), fill=(45, 50, 62))
    d.text((18, 12), "Untitled - Notepad", fill=(235, 240, 248), font=_font(22))
    d.rectangle((60, 90, 1540, 900), fill=(252, 252, 252),
                outline=(120, 120, 120))
    _taskbar(d)
    els = _taskbar_els() + [
        {"id": "E2", "role": "document", "name": "Text editor", "x": 500,
         "y": 500, "rect": [60, 90, 1540, 900], "value": "", "focused": True},
    ]
    return _wrap(img, "open notepad and type hello", {"type_hello"})


def _explorer_scene(downloads_open: bool):
    img = Image.new("RGB", (1600, 1000), (245, 247, 250))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1600, 52), fill=(230, 233, 240))
    title = "Downloads - File Explorer" if downloads_open else "Home - File Explorer"
    d.text((18, 12), title, fill=(20, 20, 20), font=_font(22))
    d.rectangle((0, 52, 320, 1000), fill=(238, 240, 245))
    d.rectangle((320, 52, 1600, 1000), fill=(255, 255, 255))
    entries = [("Home", 110), ("Gallery", 190), ("Downloads", 270),
               ("Documents", 350), ("Pictures", 430)]
    f = _font(24)
    for label, y in entries:
        fill = (190, 220, 255) if (downloads_open and label == "Downloads") else (238, 240, 245)
        d.rectangle((10, y - 22, 300, y + 34), fill=fill)
        d.text((40, y), label, fill=(20, 20, 20), font=f)
    if downloads_open:
        d.text((360, 90), "Downloads", fill=(20, 20, 20), font=_font(26))
        for i, nm in enumerate(["report.pdf", "setup.exe", "photo.jpg", "notes.txt"]):
            d.text((380, 155 + i * 46), nm, fill=(35, 35, 35), font=f)
    _taskbar(d)
    els = _taskbar_els()
    eid = 2
    for label, y in entries:
        els.append({
            "id": f"E{eid}", "role": "listitem", "name": label,
            "x": 150 // 16 * 10, "y": y // 10 * 10,
            "rect": [10, y - 22, 300, y + 34],
            "focused": downloads_open and label == "Downloads",
        })
        eid += 1
    return img, els


def scene_explorer_done():
    img, els = _explorer_scene(True)
    return _wrap(img, "open file explorer and open downloads", {"done"})


def scene_explorer_need_dl():
    img, els = _explorer_scene(False)
    return _wrap(img, "open file explorer and open downloads",
                 {"click_downloads"})


def scene_chrome_search():
    img = Image.new("RGB", (1600, 1000), (250, 250, 252))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1600, 52), fill=(40, 44, 54))
    d.rectangle((0, 52, 1600, 120), fill=(235, 238, 244))
    d.rounded_rectangle((180, 68, 1400, 112), radius=18, fill=(255, 255, 255),
                        outline=(150, 160, 180))
    d.text((205, 78), "Search or type URL", fill=(115, 120, 130), font=_font(22))
    d.rectangle((500, 300, 1100, 420), fill=(255, 255, 255),
                outline=(220, 225, 235))
    d.text((700, 345), "Google", fill=(60, 80, 200), font=_font(28))
    d.rounded_rectangle((500, 450, 1100, 510), radius=22, fill=(255, 255, 255),
                        outline=(200, 205, 215))
    d.text((525, 462), "Search Google or type URL", fill=(120, 125, 135),
           font=_font(22))
    _taskbar(d)
    els = _taskbar_els() + [
        {"id": "E2", "role": "edit", "name": "Address and search bar",
         "x": 490, "y": 90, "rect": [180, 68, 1400, 112],
         "focused": True, "value": ""},
        {"id": "E3", "role": "button", "name": "Google Search", "x": 530,
         "y": 480, "rect": [500, 450, 780, 510]},
    ]
    return _wrap(img, "open google chrome and search about virat kohli",
                 {"type_search"})


def scene_chrome_link_visual():
    img = Image.new("RGB", (1600, 1000), (248, 249, 252))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1600, 52), fill=(40, 44, 54))
    d.rectangle((0, 52, 1600, 120), fill=(235, 238, 244))
    d.rounded_rectangle((180, 68, 1400, 112), radius=18, fill=(255, 255, 255),
                        outline=(150, 160, 180))
    d.text((205, 78), "reports.example.com", fill=(60, 65, 75), font=_font(22))
    d.text((120, 200), "Quarterly Reports", fill=(25, 30, 40), font=_font(42))
    d.text((120, 300), "Choose a report to download:", fill=(60, 65, 75),
           font=_font(26))
    link_font = _font(34)
    d.text((160, 420), "Download report", fill=(35, 90, 220), font=link_font)
    tw = d.textlength("Download report", font=link_font)
    d.line((160, 462, 160 + tw, 462), fill=(35, 90, 220), width=2)
    _taskbar(d)
    els = _taskbar_els() + [
        {"id": "E2", "role": "edit", "name": "Address and search bar",
         "x": 490, "y": 90, "rect": [180, 68, 1400, 112], "value": ""},
    ]
    bboxes = {"click_link_visual": (150, 400, 160 + tw + 10, 480)}
    return _wrap(img, "open the Download report link on the page",
                 {"click_link_visual"}, bboxes)


def scene_paint_color_visual():
    img = Image.new("RGB", (1600, 1000), (245, 246, 250))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1600, 52), fill=(55, 60, 75))
    d.text((18, 12), "Paint", fill=(240, 244, 250), font=_font(22))
    d.rectangle((80, 110, 1520, 800), fill=(255, 255, 255),
                outline=(150, 155, 170), width=2)
    swatches = [("red", (220, 40, 40), 320), ("green", (40, 170, 80), 480),
                ("blue", (40, 90, 220), 640), ("yellow", (240, 205, 40), 800)]
    f = _font(22)
    for name, color, x in swatches:
        d.ellipse((x, 840, x + 70, 910), fill=color, outline=(60, 60, 60),
                  width=2)
        d.text((x + 4, 918), name, fill=(30, 30, 30), font=f)
    _taskbar(d)
    els = _taskbar_els() + [
        {"id": "E2", "role": "canvas", "name": "Drawing canvas", "x": 500,
         "y": 450, "rect": [80, 110, 1520, 800]},
    ]
    bboxes = {"click_blue": (630, 830, 720, 950)}
    return _wrap(img, "in paint, choose the blue color", {"click_blue"}, bboxes)


def scene_desktop_this_pc_visual():
    img = Image.new("RGB", (1600, 1000), (30, 50, 90))
    d = ImageDraw.Draw(img)
    # subtle desktop wallpaper gradient blocks
    d.rectangle((0, 0, 1600, 500), fill=(28, 46, 86))
    d.rectangle((0, 500, 1600, 1000), fill=(38, 62, 108))
    d.rounded_rectangle((90, 100, 190, 190), radius=8, fill=(70, 120, 190),
                        outline=(220, 235, 255), width=3)
    d.rectangle((115, 190, 165, 205), fill=(200, 210, 225))
    d.text((78, 214), "This PC", fill=(240, 244, 250), font=_font(22))
    d.rounded_rectangle((90, 300, 190, 390), radius=8, fill=(200, 170, 60),
                        outline=(255, 240, 200), width=3)
    d.text((92, 404), "Files", fill=(240, 244, 250), font=_font(22))
    _taskbar(d)
    els = _taskbar_els()
    bboxes = {"open_this_pc": (60, 80, 230, 250)}
    return _wrap(img, "open This PC from the desktop", {"open_this_pc"},
                 bboxes)


SCENES = {
    "start_calculator": scene_start_calculator,
    "calc_running": scene_calc_running,
    "notepad_done": scene_notepad_done,
    "notepad_verify_visual": scene_notepad_verify_visual,
    "notepad_empty": scene_notepad_empty,
    "explorer_done": scene_explorer_done,
    "explorer_need_dl": scene_explorer_need_dl,
    "chrome_search": scene_chrome_search,
    "chrome_link_visual": scene_chrome_link_visual,
    "paint_color_visual": scene_paint_color_visual,
    "desktop_this_pc_visual": scene_desktop_this_pc_visual,
}


def scene_parts(name):
    sc = SCENES[name]()
    _img, _els, fg, _hist, _jpeg = _scene_raw(name, sc)
    return sc


def _scene_raw(name, sc):
    """Return image, UIA element list, foreground title, history for a scene."""
    img = sc["img"]
    if name == "start_calculator":
        _i, jpeg, els, _intent, _p = lp.make_state()
        return img, els, "Search", []
    if name == "calc_running":
        # rebuild element list identical to scene_calc_running
        els = _taskbar_els()
        labels = [("7", 0, 0), ("8", 1, 0), ("9", 2, 0), ("+", 3, 0),
                  ("4", 0, 1), ("5", 1, 1), ("6", 2, 1), ("=", 3, 1),
                  ("1", 0, 2), ("2", 1, 2), ("3", 2, 2), ("C", 3, 2)]
        eid = 2
        for label, col, row in labels:
            x0 = 560 + col * 120
            y0 = 340 + row * 140
            els.append({
                "id": f"E{eid}", "role": "button", "name": label,
                "x": int((x0 + 52) / 1600 * 1000),
                "y": int((y0 + 58) / 1000 * 1000),
                "rect": [x0, y0, x0 + 105, y0 + 115], "focused": False,
            })
            eid += 1
        return img, els, "Calculator", []
    if name in ("notepad_done", "notepad_verify_visual", "notepad_empty"):
        val = "hello" if name == "notepad_done" else ""
        els = _taskbar_els() + [
            {"id": "E2", "role": "document", "name": "Text editor", "x": 500,
             "y": 500, "rect": [60, 90, 1540, 900], "value": val,
             "focused": True},
        ]
        fg = ("hello - Notepad" if name == "notepad_done"
              else "Untitled - Notepad")
        return img, els, fg, []
    if name == "explorer_done":
        _img, els = _explorer_scene(True)
        return img, els, "Downloads - File Explorer", []
    if name == "explorer_need_dl":
        _img, els = _explorer_scene(False)
        return img, els, "Home - File Explorer", []
    if name == "chrome_search":
        els = _taskbar_els() + [
            {"id": "E2", "role": "edit", "name": "Address and search bar",
             "x": 490, "y": 90, "rect": [180, 68, 1400, 112],
             "focused": True, "value": ""},
            {"id": "E3", "role": "button", "name": "Google Search", "x": 530,
             "y": 480, "rect": [500, 450, 780, 510]},
        ]
        return img, els, "New Tab - Google Chrome", []
    if name == "chrome_link_visual":
        els = _taskbar_els() + [
            {"id": "E2", "role": "edit", "name": "Address and search bar",
             "x": 490, "y": 90, "rect": [180, 68, 1400, 112], "value": ""},
        ]
        return img, els, "Quarterly Reports - Google Chrome", []
    if name == "paint_color_visual":
        els = _taskbar_els() + [
            {"id": "E2", "role": "canvas", "name": "Drawing canvas", "x": 500,
             "y": 450, "rect": [80, 110, 1520, 800]},
        ]
        return img, els, "Paint", []
    if name == "desktop_this_pc_visual":
        return img, _taskbar_els(), "Desktop", []
    raise KeyError(name)


def _xy_in_bbox(x, y, bbox):
    l, t, r, b = bbox
    nx = x / 1000 * 1600
    ny = y / 1000 * 1000
    return l <= nx <= r and t <= ny <= b


def score_record(rec):
    """Return (ok, tags) for a recorded model action against its scene."""
    sc = SCENES[rec["scene"]]()
    accepted = sc["accepted"]
    a = rec.get("action") or {}
    _img, els, _fg, _hist = _scene_raw(rec["scene"], sc)
    emap = {e["id"]: e for e in els}
    action = str(a.get("action") or "").lower()
    eid = str(a.get("element_id") or "").strip().upper()
    text = str(a.get("text") or "").lower()
    x = a.get("x")
    y = a.get("y")
    tags = set()
    if action == "done":
        tags.add("done")
    if action == "type":
        if "virat" in text or ("kohli" in text):
            tags.add("type_search")
        if "hello" in text:
            tags.add("type_hello")
    if action in ("click", "double_click", "right_click"):
        el = emap.get(eid)
        nm = (el["name"] if el else "").lower()
        if action == "click":
            if "calculator" in nm:
                tags.add("click_calculator")
            if nm == "downloads":
                tags.add("click_downloads")
            if nm == "1":
                tags.add("click_one")
        # coordinate-based visual checks
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            for tag, bbox in (sc.get("bboxes") or {}).items():
                if _xy_in_bbox(x, y, bbox):
                    tags.add(tag)
        tags.add(f"{action}:{eid}:{nm}")
    return bool(tags & accepted), sorted(tags)


def _task_intent(user):
    return agent.Intent(seq=1, ts=time.time(), text=user)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=1)
    ap.add_argument("--rounds", type=int, default=1)
    ap.add_argument("--models", default="gpt-4.1-mini,gpt-5-nano")
    ap.add_argument("--modes", default="high1600,low1024,text_only")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    client, _style = agent._get_azure_client()
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    modes = [m.strip() for m in args.modes.split(",") if m.strip()]
    mode_cfg = {
        "high1600": ("high", 1600),
        "high1024": ("high", 1024),
        "low1024": ("low", 1024),
        "low1600": ("low", 1600),
        "text_only": (None, None),
    }
    static = agent._build_task_static_prompt()
    records = []
    for rnd in range(args.rounds):
        for rep in range(args.reps):
            for model in models:
                lp.GLOBAL_MODEL = model
                lp.GLOBAL_EFFORT = None
                for mode in modes:
                    detail, width = mode_cfg[mode]
                    for sname in SCENES:
                        sc = SCENES[sname]()
                        img = sc["img"]
                        els, fg, hist = _scene_raw(sname, sc)[1:]
                        intent = _task_intent(sc["user"])
                        dyn = agent._build_task_dynamic_prompt(
                            intent, 1, 20, els, fg, "", hist, img.size
                        )
                        out_img = img
                        if width is not None:
                            out_img = img.resize(
                                (width, round(img.height * width / img.width)),
                                Image.LANCZOS,
                            )
                        jpeg = _jpeg(out_img)
                        rec = {
                            "round": rnd + 1, "rep": rep + 1, "model": model,
                            "mode": mode, "scene": sname, "task": sc["user"],
                        }
                        t0 = time.perf_counter()
                        try:
                            out = await lp.call_responses(
                                client,
                                dyn if detail is not None else
                                lp.text_only_prompt(dyn),
                                jpeg if detail is not None else None,
                                detail=detail or "high",
                                static_prefix=static,
                            )
                            rec["latency_ms"] = round(out["latency_ms"], 1)
                            rec["usage"] = out.get("usage")
                            rec["text"] = out.get("text", "")[:500]
                            try:
                                obj = agent._parse_json_object(
                                    out.get("text", "")
                                )
                            except Exception:
                                obj = {}
                            rec["action"] = {
                                "action": obj.get("action"),
                                "element_id": obj.get("element_id"),
                                "x": obj.get("x"),
                                "y": obj.get("y"),
                                "text": obj.get("text"),
                            }
                            rec["raw_ok"] = True
                        except Exception as e:
                            rec["ok"] = False
                            rec["error"] = f"{type(e).__name__}: {str(e)[:200]}"
                            rec["latency_ms"] = round(
                                (time.perf_counter() - t0) * 1000, 1
                            )
                            rec["action"] = {}
                        if rec.get("raw_ok"):
                            ok, tags = score_record(rec)
                            rec["ok"] = ok
                            rec["tags"] = tags
                        records.append(rec)
                        a = rec.get("action") or {}
                        print(
                            f"[{model}/{mode}/{sname}] ok={rec['ok']} "
                            f"lat={rec['latency_ms']/1000:.2f}s "
                            f"act={a.get('action')}:{a.get('element_id') or ''}"
                            f":{str(a.get('text') or '')[:28]!r} "
                            f"in={(rec.get('usage') or {}).get('input_tokens')} "
                            f"cached={(rec.get('usage') or {}).get('cached_input_tokens')}",
                            flush=True,
                        )

    print("\n=== ACCURACY BY MODEL/MODE ===")
    combos = []
    for model in models:
        for mode in modes:
            combos.append((model, mode))
    for model, mode in combos:
        rs = [r for r in records if r["model"] == model and r["mode"] == mode]
        if not rs:
            continue
        oks = [r for r in rs if r.get("ok")]
        lats = [r["latency_ms"] for r in rs if r.get("usage")]
        ins = [(r.get("usage") or {}).get("input_tokens", 0) for r in rs if r.get("usage")]
        cached = [(r.get("usage") or {}).get("cached_input_tokens", 0) for r in rs if r.get("usage")]
        print(
            f"{model:13s} {mode:10s} acc={len(oks)}/{len(rs)} "
            f"lat_med={statistics.median(lats)/1000 if lats else 0:.2f}s "
            f"in_med={statistics.median(ins) if ins else '-'} "
            f"cached_med={statistics.median(cached) if cached else '-'}"
        )
    print("\n=== FAILURES ===")
    for r in records:
        if not r.get("ok"):
            a = r.get("action") or {}
            print(
                f"{r['model']:13s} {r['mode']:9s} {r['scene']:24s} "
                f"act={a.get('action')}:{a.get('element_id') or ''}:"
                f"{str(a.get('text') or '')[:42]!r} "
                f"xy=({a.get('x')},{a.get('y')}) {r.get('error','')}"
            )
    out = args.out or str(
        ROOT / "experiments" / "results" /
        f"decision_{time.strftime('%Y%m%d_%H%M%S')}.json"
    )
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(records, indent=2, ensure_ascii=False),
                         encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    asyncio.run(main())
