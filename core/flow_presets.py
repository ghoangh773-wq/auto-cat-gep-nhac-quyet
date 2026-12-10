import copy
import json
import os
import sys

if getattr(sys, "frozen", False):
    _BASE_DIR = os.path.dirname(sys.executable)
else:
    _BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FLOW_PRESETS_PATH = os.path.join(_BASE_DIR, "flow_presets.json")

BUILTIN_FLOW_PRESETS = {
    "Mặc định (Tùy chỉnh)": None,
    "🔥 Flow Bán Hàng TikTok (9:16)": {
        "aspect_name": "TikTok (9:16 - Dọc)",
        "speed": 1.2,
        "silence": {"enabled": True, "level": "Sát", "noise_db": -30.0, "min_silence_sec": 0.22, "padding_sec": 0.05},
        "denoise": {"enabled": True, "level": "medium", "normalize_voice": True},
        "merge_opts": {"crossfade": True, "transition": "slideleft", "transition_label": "Trượt trái", "fade_sec": 0.45},
        "vietsub": {"enabled": True, "fontsize_pct": 3.2, "color_name": "Vàng", "bg_box": True},
        "bgm": {"orig_vol": 1.15, "bgm_vol": 0.25},
        "smart_flow": True,
    },
    "⚡ Flow Review Nhanh (1.5x)": {
        "aspect_name": "TikTok (9:16 - Dọc)",
        "speed": 1.5,
        "silence": {"enabled": True, "level": "Cực sát", "noise_db": -26.0, "min_silence_sec": 0.14, "padding_sec": 0.02},
        "denoise": {"enabled": True, "level": "medium", "normalize_voice": True},
        "merge_opts": {"crossfade": True, "transition": "dissolve", "transition_label": "Hòa tan (Dissolve)", "fade_sec": 0.45},
        "vietsub": {"enabled": True, "fontsize_pct": 3.2, "color_name": "Trắng", "bg_box": True},
        "bgm": {"orig_vol": 1.1, "bgm_vol": 0.20},
        "smart_flow": True,
    },
    "📺 Flow YouTube / Vlog (16:9)": {
        "aspect_name": "YouTube (16:9 - Ngang)",
        "speed": 1.0,
        "silence": {"enabled": True, "level": "Vừa", "noise_db": -34.0, "min_silence_sec": 0.40, "padding_sec": 0.10},
        "denoise": {"enabled": True, "level": "light", "normalize_voice": True},
        "merge_opts": {"crossfade": True, "transition": "fade", "transition_label": "Mờ dần (Fade)", "fade_sec": 0.7},
        "vietsub": {"enabled": False, "fontsize_pct": 3.0, "color_name": "Vàng", "bg_box": True},
        "bgm": {"orig_vol": 1.0, "bgm_vol": 0.20},
        "smart_flow": True,
    },
}


def load_user_flow_presets():
    if os.path.exists(FLOW_PRESETS_PATH):
        try:
            with open(FLOW_PRESETS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def save_user_flow_preset(name, snapshot):
    user_presets = load_user_flow_presets()
    user_presets[name] = copy.deepcopy(snapshot)
    with open(FLOW_PRESETS_PATH, "w", encoding="utf-8") as f:
        json.dump(user_presets, f, ensure_ascii=False, indent=2)


def delete_user_flow_preset(name):
    user_presets = load_user_flow_presets()
    if name in user_presets:
        del user_presets[name]
        with open(FLOW_PRESETS_PATH, "w", encoding="utf-8") as f:
            json.dump(user_presets, f, ensure_ascii=False, indent=2)
        return True
    return False


def get_all_flow_preset_names():
    names = list(BUILTIN_FLOW_PRESETS.keys())
    for k in load_user_flow_presets().keys():
        if k not in names:
            names.append(k)
    return names


def get_flow_preset_data(name):
    if name in BUILTIN_FLOW_PRESETS:
        return copy.deepcopy(BUILTIN_FLOW_PRESETS[name])
    user_presets = load_user_flow_presets()
    if name in user_presets:
        return copy.deepcopy(user_presets[name])
    return None
